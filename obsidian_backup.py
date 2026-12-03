"""
Obsidian Vault Backup
---------------------
Pick your Obsidian vault folders and this tool uploads every file as-is (same folder
structure, no zip) to Cloudflare R2 or any S3-compatible storage such as Backblaze B2.
Only new or changed files are uploaded. If files already exist in the cloud and would
be replaced, you are asked whether to overwrite them.

Build a single exe (on Windows):
    pip install boto3 pyinstaller
    pyinstaller --onefile --windowed --name ObsidianBackup obsidian_backup.py
"""
import json
import mimetypes
import os
import queue
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

APP_NAME = "ObsidianBackup"
PREFIX = "obsidian-backups/"  # every vault is stored under obsidian-backups/<VaultName>/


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


def vault_prefix(vault: Path) -> str:
    return f"{PREFIX}{vault.name}/"


def list_remote(client, bucket: str, prefix: str) -> dict:
    """Return {key: object-info} for everything already stored under prefix."""
    found = {}
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            found[obj["Key"]] = obj
    return found


def plan_backup(vault: Path, remote: dict):
    """Compare local files with the cloud. Returns (new, changed, unchanged) lists
    of (local_path, key, size). A file counts as unchanged when its size matches and
    it has not been modified since it was uploaded."""
    prefix = vault_prefix(vault)
    new, changed, unchanged = [], [], []
    for folder, _, names in os.walk(vault):
        for name in names:
            path = Path(folder) / name
            try:
                st = path.stat()
            except OSError:
                continue  # unreadable / vanished file
            key = prefix + path.relative_to(vault).as_posix()
            item = (path, key, st.st_size)
            obj = remote.get(key)
            if obj is None:
                new.append(item)
            elif obj["Size"] == st.st_size and obj["LastModified"].timestamp() >= st.st_mtime:
                unchanged.append(item)
            else:
                changed.append(item)
    return new, changed, unchanged


def upload_files(client, bucket: str, tasks: list, on_progress=None, workers: int = 8) -> list:
    """Upload (path, key, size) tasks in parallel. Returns a list of (path, error) failures.
    on_progress(files_done, files_total, bytes_done, bytes_total) may be called from any thread."""
    total_bytes = max(sum(t[2] for t in tasks), 1)
    lock = threading.Lock()
    state = {"bytes": 0, "files": 0}
    transfer = TransferConfig(use_threads=False)  # we already parallelise across files

    def report():
        if on_progress:
            on_progress(state["files"], len(tasks), min(state["bytes"], total_bytes), total_bytes)

    def on_bytes(n):
        with lock:
            state["bytes"] += n
        report()

    def send(path: Path, key: str):
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        client.upload_file(
            str(path), bucket, key,
            ExtraArgs={"ContentType": ctype}, Callback=on_bytes, Config=transfer,
        )

    failed = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(send, p, k): p for p, k, _ in tasks}
        for fut in as_completed(futures):
            try:
                fut.result()
            except Exception as err:  # keep uploading the other files
                failed.append((futures[fut], str(err)))
            with lock:
                state["files"] += 1
            report()
    return failed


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
        done, failed_vaults = 0, 0
        for vault, tasks in jobs:
            last = {"pct": -1}

            def on_progress(files, total_files, sent, total, name=vault.name):
                pct = int(sent * 100 / total)
                if pct != last["pct"] or files == total_files:
                    last["pct"] = pct
                    events.put(("progress", pct))
                    events.put(("status", f"Uploading '{name}': {files}/{total_files} files"))

            try:
                events.put(("status", f"Uploading '{vault.name}' ({len(tasks)} files)…"))
                failures = upload_files(client, cfg["bucket"], tasks, on_progress)
                if failures:
                    failed_vaults += 1
                    events.put(("log", f"✘ {vault.name}: {len(failures)} of {len(tasks)} files failed."))
                    for path, err in failures[:3]:
                        events.put(("log", f"    {path.name}: {err}"))
                else:
                    size = human_size(sum(t[2] for t in tasks))
                    events.put(("log", f"✔ {vault.name}: {len(tasks)} files uploaded ({size})."))
                    done += 1
            except Exception as err:
                events.put(("log", f"✘ {vault.name} failed: {err}"))
                failed_vaults += 1
        events.put(("finished", done, failed_vaults))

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
            root.config(cursor="watch")
            for vault in selected:
                if not vault.is_dir():
                    write_log(f"✘ {vault} no longer exists - skipped.")
                    continue
                status.set(f"Checking '{vault.name}'…")
                root.update_idletasks()
                remote = list_remote(client, cfg["bucket"], vault_prefix(vault))
                new, changed, same = plan_backup(vault, remote)

                if not new and not changed:
                    write_log(f"✔ {vault.name} is already up to date ({len(same)} files).")
                    continue
                if changed:  # existing cloud files would be replaced -> ask first
                    newest = max(o["LastModified"] for o in remote.values())
                    sample = "\n".join(f"   • {p.relative_to(vault).as_posix()}" for p, _, _ in changed[:5])
                    more = f"\n   …and {len(changed) - 5} more" if len(changed) > 5 else ""
                    root.config(cursor="")
                    answer = messagebox.askyesno(
                        "Backup already exists",
                        f"'{vault.name}' is already in the cloud ({len(remote)} files, "
                        f"{human_size(sum(o['Size'] for o in remote.values()))}, "
                        f"last updated {newest.astimezone().strftime('%Y-%m-%d %H:%M')}).\n\n"
                        f"Overwrite {len(changed)} changed file(s) and add {len(new)} new file(s)?\n"
                        f"({len(same)} unchanged files will be skipped)\n\n{sample}{more}",
                    )
                    root.config(cursor="watch")
                    if not answer:
                        write_log(f"– {vault.name} skipped (kept existing backup).")
                        continue
                jobs.append((vault, new + changed))
        except (ClientError, BotoCoreError) as err:
            root.config(cursor="")
            messagebox.showerror("Cloud error", f"Could not reach the cloud storage:\n\n{err}")
            return
        finally:
            root.config(cursor="")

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
