"""
Obsidian Vault Backup
---------------------
Pick your Obsidian vault folders, and this tool zips each one and uploads it to
Cloudflare R2 (or any S3-compatible storage such as Backblaze B2). If a backup with the same name already
exists in the cloud, you are asked whether to overwrite it.

Build a single exe (on Windows):
    pip install boto3 pyinstaller
    pyinstaller --onefile --windowed --name ObsidianBackup obsidian_backup.py
"""
import json
import os
import queue
import re
import tempfile
import threading
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

APP_NAME = "ObsidianBackup"
PREFIX = "obsidian-backups/"  # all backups live under this "folder" in the bucket


# --------------------------------------------------------------------------- #
# Config (stored per-user, outside the exe, so the exe stays portable)
# --------------------------------------------------------------------------- #
def config_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    folder = Path(base) / APP_NAME
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "config.json"


def load_config() -> dict:
    try:
        return json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"endpoint": "", "key_id": "", "app_key": "", "bucket": "", "vaults": []}


def save_config(cfg: dict) -> None:
    config_path().write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def is_configured(cfg: dict) -> bool:
    return all(cfg.get(k) for k in ("endpoint", "key_id", "app_key", "bucket"))


# --------------------------------------------------------------------------- #
# Core logic (no GUI code here)
# --------------------------------------------------------------------------- #
def make_client(cfg: dict):
    endpoint = cfg["endpoint"].strip().rstrip("/")
    if not endpoint.startswith("http"):
        endpoint = "https://" + endpoint
    parsed = urlparse(endpoint)  # keep only scheme + host, drop any pasted path
    endpoint = f"{parsed.scheme}://{parsed.netloc}"
    match = re.search(r"s3\.([a-z0-9-]+)\.backblazeb2\.com", endpoint)
    if match:  # Backblaze B2
        region = match.group(1)
    elif "r2.cloudflarestorage.com" in endpoint:  # Cloudflare R2
        region = "auto"
    else:
        region = "us-east-1"

    base = dict(signature_version="s3v4", retries={"max_attempts": 3})
    try:  # newer botocore adds checksums that some S3-compatible services dislike
        conf = Config(
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            **base,
        )
    except TypeError:  # older botocore doesn't know these options
        conf = Config(**base)

    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=region,
        aws_access_key_id=cfg["key_id"].strip(),
        aws_secret_access_key=cfg["app_key"].strip(),
        config=conf,
    )


def backup_key(vault: Path) -> str:
    return f"{PREFIX}{vault.name}.zip"


def check_connection(client, bucket: str) -> None:
    """Raises if the credentials/bucket are wrong. Works with object-scoped tokens."""
    client.list_objects_v2(Bucket=bucket, MaxKeys=1)


def remote_info(client, bucket: str, key: str):
    """Return {'size', 'modified'} if the object exists, else None."""
    try:
        head = client.head_object(Bucket=bucket, Key=key)
        return {"size": head["ContentLength"], "modified": head["LastModified"]}
    except ClientError as err:
        code = str(err.response.get("Error", {}).get("Code", ""))
        if code in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def zip_vault(vault: Path, dest: Path, on_progress=None) -> int:
    """Zip the vault folder into dest. Returns number of files skipped (unreadable)."""
    files = [Path(r) / f for r, _, names in os.walk(vault) for f in names]
    skipped = 0
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for i, path in enumerate(files, 1):
            try:
                zf.write(path, Path(vault.name) / path.relative_to(vault))
            except OSError:
                skipped += 1
            if on_progress:
                on_progress(i, len(files))
    return skipped


def upload_zip(client, bucket: str, zip_path: Path, key: str, on_progress=None) -> None:
    total = zip_path.stat().st_size or 1
    sent = 0

    def cb(n):
        nonlocal sent
        sent += n
        if on_progress:
            on_progress(min(sent, total), total)

    client.upload_file(str(zip_path), bucket, key, Callback=cb)


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


# --------------------------------------------------------------------------- #
# GUI
# --------------------------------------------------------------------------- #
def main() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    try:  # crisp text on high-DPI Windows screens
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    cfg = load_config()
    events: "queue.Queue[tuple]" = queue.Queue()

    root = tk.Tk()
    root.title("Obsidian Vault Backup")
    root.geometry("620x470")
    root.minsize(560, 420)

    # ---- layout ---------------------------------------------------------- #
    frame = ttk.Frame(root, padding=14)
    frame.pack(fill="both", expand=True)

    ttk.Label(frame, text="Your Obsidian vaults", font=("Segoe UI", 12, "bold")).pack(anchor="w")
    ttk.Label(frame, text="Add the vault folders you want to back up, then select them and click Back up.").pack(
        anchor="w", pady=(0, 8)
    )

    list_frame = ttk.Frame(frame)
    list_frame.pack(fill="both", expand=True)
    listbox = tk.Listbox(list_frame, selectmode="extended", activestyle="none", height=8)
    scroll = ttk.Scrollbar(list_frame, command=listbox.yview)
    listbox.config(yscrollcommand=scroll.set)
    listbox.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")

    btn_row = ttk.Frame(frame)
    btn_row.pack(fill="x", pady=8)
    add_btn = ttk.Button(btn_row, text="Add vault…")
    remove_btn = ttk.Button(btn_row, text="Remove")
    settings_btn = ttk.Button(btn_row, text="Cloud settings…")
    add_btn.pack(side="left")
    remove_btn.pack(side="left", padx=6)
    settings_btn.pack(side="right")

    backup_btn = ttk.Button(frame, text="Back up selected vaults")
    backup_btn.pack(fill="x", pady=(4, 8), ipady=4)

    progress = ttk.Progressbar(frame, maximum=100)
    progress.pack(fill="x")
    status = tk.StringVar(value="Ready.")
    ttk.Label(frame, textvariable=status, wraplength=580).pack(anchor="w", pady=(6, 0))

    log = tk.Text(frame, height=6, state="disabled", wrap="word")
    log.pack(fill="both", expand=False, pady=(8, 0))

    # ---- helpers --------------------------------------------------------- #
    def write_log(line: str):
        log.config(state="normal")
        log.insert("end", line + "\n")
        log.see("end")
        log.config(state="disabled")

    def refresh_list():
        listbox.delete(0, "end")
        for v in cfg["vaults"]:
            listbox.insert("end", v)

    def set_busy(busy: bool):
        state = "disabled" if busy else "normal"
        for b in (add_btn, remove_btn, settings_btn, backup_btn):
            b.config(state=state)

    # ---- vault list ------------------------------------------------------ #
    def add_vault():
        folder = filedialog.askdirectory(title="Select your Obsidian vault folder")
        if not folder:
            return
        path = Path(folder)
        if not (path / ".obsidian").is_dir():
            if not messagebox.askyesno(
                "Not an Obsidian vault?",
                "This folder has no '.obsidian' subfolder, so it may not be a vault.\n\nAdd it anyway?",
            ):
                return
        if str(path) in cfg["vaults"]:
            messagebox.showinfo("Already added", "That vault is already in the list.")
            return
        if any(Path(v).name == path.name for v in cfg["vaults"]):
            messagebox.showwarning(
                "Same folder name",
                f"Another vault is already called '{path.name}'. Backups are named after the "
                "folder, so they would overwrite each other. Rename one of the folders first.",
            )
            return
        cfg["vaults"].append(str(path))
        save_config(cfg)
        refresh_list()

    def remove_vault():
        for idx in reversed(listbox.curselection()):
            del cfg["vaults"][idx]
        save_config(cfg)
        refresh_list()

    # ---- cloud settings -------------------------------------------------- #
    def open_settings():
        win = tk.Toplevel(root)
        win.title("Cloud settings (Cloudflare R2)")
        win.transient(root)
        win.grab_set()
        body = ttk.Frame(win, padding=14)
        body.pack(fill="both", expand=True)

        fields = [
            ("S3 endpoint", "endpoint", "", False),
            ("Access Key ID", "key_id", "", False),
            ("Secret Access Key", "app_key", "", True),
            ("Bucket name", "bucket", "", False),
        ]
        vars_ = {}
        for row, (label, key, hint, secret) in enumerate(fields):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", pady=4)
            var = tk.StringVar(value=cfg.get(key, ""))
            ttk.Entry(body, textvariable=var, width=42, show="•" if secret else "").grid(
                row=row, column=1, padx=(10, 0), pady=4
            )
            vars_[key] = var
        ttk.Label(
            body,
            text="Cloudflare R2: use the S3 API endpoint, e.g.\n"
            "https://<account-id>.r2.cloudflarestorage.com  (no bucket name at the end),\n"
            "plus an R2 API token with 'Object Read & Write' permission.",
            foreground="#666",
        ).grid(row=len(fields), column=0, columnspan=2, sticky="w", pady=(8, 8))

        def test_and_save():
            new = {k: v.get().strip() for k, v in vars_.items()}
            if not all(new.values()):
                messagebox.showwarning("Missing info", "Please fill in all four fields.", parent=win)
                return
            win.config(cursor="watch")
            win.update_idletasks()
            try:
                check_connection(make_client(new), new["bucket"])
            except (ClientError, BotoCoreError, ValueError) as err:
                win.config(cursor="")
                messagebox.showerror("Connection failed", f"Could not connect:\n\n{err}", parent=win)
                return
            win.config(cursor="")
            cfg.update(new)
            save_config(cfg)
            messagebox.showinfo("Connected", "Connection works. Settings saved.", parent=win)
            win.destroy()

        ttk.Button(body, text="Test & save", command=test_and_save).grid(
            row=len(fields) + 1, column=0, columnspan=2, sticky="e"
        )
        root.wait_window(win)

    # ---- backup ---------------------------------------------------------- #
    def worker(client, jobs):
        done, failed = 0, 0
        for vault, key in jobs:
            tmp = None
            try:
                fd, tmp = tempfile.mkstemp(suffix=".zip", prefix="obsidian_")
                os.close(fd)
                events.put(("status", f"Compressing '{vault.name}'…"))
                skipped = zip_vault(
                    vault, Path(tmp), lambda i, n: events.put(("progress", i * 100 / max(n, 1)))
                )
                if skipped:
                    events.put(("log", f"  {skipped} file(s) in '{vault.name}' could not be read and were skipped."))
                events.put(("status", f"Uploading '{vault.name}'…"))
                upload_zip(
                    client, cfg["bucket"], Path(tmp), key,
                    lambda s, t: events.put(("progress", s * 100 / t)),
                )
                events.put(("log", f"✔ {vault.name} uploaded ({human_size(Path(tmp).stat().st_size)})."))
                done += 1
            except Exception as err:  # keep going with the other vaults
                events.put(("log", f"✘ {vault.name} failed: {err}"))
                failed += 1
            finally:
                if tmp and os.path.exists(tmp):
                    os.remove(tmp)
        events.put(("finished", done, failed))

    def start_backup():
        if not is_configured(cfg):
            messagebox.showinfo("Set up cloud first", "Enter your Cloudflare R2 details first.")
            open_settings()
            if not is_configured(cfg):
                return
        selected = [Path(cfg["vaults"][i]) for i in listbox.curselection()]
        if not selected:
            messagebox.showinfo("Nothing selected", "Select one or more vaults in the list first.")
            return

        try:
            client = make_client(cfg)
            jobs = []
            for vault in selected:
                if not vault.is_dir():
                    write_log(f"✘ {vault} no longer exists - skipped.")
                    continue
                key = backup_key(vault)
                info = remote_info(client, cfg["bucket"], key)
                if info:
                    when = info["modified"].astimezone().strftime("%Y-%m-%d %H:%M")
                    if not messagebox.askyesno(
                        "Backup already exists",
                        f"A backup of '{vault.name}' already exists in the cloud\n"
                        f"({human_size(info['size'])}, last updated {when}).\n\nOverwrite it?",
                    ):
                        write_log(f"– {vault.name} skipped (kept existing backup).")
                        continue
                jobs.append((vault, key))
        except (ClientError, BotoCoreError) as err:
            messagebox.showerror("Cloud error", f"Could not reach the cloud storage:\n\n{err}")
            return

        if not jobs:
            status.set("Nothing to upload.")
            return
        set_busy(True)
        progress["value"] = 0
        threading.Thread(target=worker, args=(client, jobs), daemon=True).start()

    def poll():
        try:
            while True:
                ev = events.get_nowait()
                if ev[0] == "status":
                    status.set(ev[1])
                elif ev[0] == "progress":
                    progress["value"] = ev[1]
                elif ev[0] == "log":
                    write_log(ev[1])
                elif ev[0] == "finished":
                    set_busy(False)
                    progress["value"] = 100 if ev[2] == 0 else 0
                    status.set(f"Finished: {ev[1]} uploaded, {ev[2]} failed.")
        except queue.Empty:
            pass
        root.after(100, poll)

    add_btn.config(command=add_vault)
    remove_btn.config(command=remove_vault)
    settings_btn.config(command=open_settings)
    backup_btn.config(command=start_backup)

    refresh_list()
    poll()
    if not is_configured(cfg):
        root.after(300, lambda: (messagebox.showinfo(
            "Welcome", "First, enter your Cloudflare R2 details."), open_settings()))
    root.mainloop()


if __name__ == "__main__":
    main()
