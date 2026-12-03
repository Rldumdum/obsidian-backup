# Obsidian Vault Backup

A small Windows app that backs up your [Obsidian](https://obsidian.md) vaults to the cloud with a few clicks. Pick your vault folders, press a button, and every file is uploaded as-is (same folder structure, no zip) to Cloudflare R2 (10 GB free). Only new or changed files are uploaded, and if existing files in the cloud would be replaced, the app asks first.

It ships as a **single `.exe` file with no installation**.

## Features

- Pick one or more vault folders with a normal folder-picker dialog
- Remembers your vaults and cloud settings between runs
- Uploads your notes exactly as they are, including the `.obsidian` folder (plugins, themes, settings), so you can browse them in the Cloudflare dashboard
- Uploads several files at once, with a progress bar
- Skips files that haven't changed, so repeat backups are fast
- Asks "Overwrite?" if changed files already exist in the cloud, showing how many would be replaced
- Keeps going if one vault fails, and reports which ones succeeded
- Works with any S3-compatible storage (for example Backblaze B2), not only R2

## Quick start

### 1. Set up Cloudflare R2 (one time)

1. In the Cloudflare dashboard, go to **R2** and create a bucket. Keep it private.
2. Go to **R2 → Manage API tokens** and create a token with **Object Read & Write** permission, ideally limited to that bucket.
3. Copy the **Access Key ID** and **Secret Access Key**. The secret is shown only once.
4. Copy your S3 API endpoint from **R2 → your bucket → Settings**. It looks like `https://<account-id>.r2.cloudflarestorage.com`. Don't add the bucket name to the end.

R2's free tier includes 10 GB-month of storage, which is plenty for most text-based vaults. Check Cloudflare's pricing page for current limits.

### 2. Run the app

Double-click `ObsidianBackup.exe`. On first launch it asks for:

| Field | Value |
|---|---|
| S3 endpoint | `https://<account-id>.r2.cloudflarestorage.com` |
| Access Key ID | from your R2 API token |
| Secret Access Key | from your R2 API token |
| Bucket name | the bucket you created |

Click **Test & save**. The app checks the connection before saving.

### 3. Back up

1. Click **Add vault…** and choose your vault folder. Repeat for each vault.
2. Select the vaults to back up in the list.
3. Click **Back up selected vaults**.

Each vault is stored in your bucket as `obsidian-backups/<VaultFolderName>/...`, with the same folders and file names as on your computer.

Running it again later only uploads new and changed files. If some files already in the cloud have changed locally, the app lists a few of them and asks whether to overwrite. Choose **No** to skip that vault and keep the existing cloud copy.

> Windows may show a "Windows protected your PC" warning the first time, because the exe is not code-signed. Click **More info → Run anyway**.

## Building the exe

The exe has to be built on Windows. Both methods produce a single `ObsidianBackup.exe`.

**Option A: on a Windows PC with Python 3.10+**

1. Put `build_windows.bat`, `obsidian_backup.py` and `requirements.txt` in one folder.
2. Double-click `build_windows.bat`.
3. Find the result in `dist\ObsidianBackup.exe`.

Or run the commands yourself:

```
pip install -r requirements.txt pyinstaller
pyinstaller --onefile --windowed --name ObsidianBackup obsidian_backup.py
```

**Option B: with GitHub Actions (no Python needed locally)**

1. Create a GitHub repository containing `obsidian_backup.py` and `requirements.txt`.
2. Add `build-exe.yml` at `.github/workflows/build-exe.yml`.
3. Commit to `main` (the build starts automatically), or open the **Actions** tab, choose **Build Windows exe**, and click **Run workflow**.
4. When the build finishes, open the **Releases** page of your repository (right-hand sidebar) and download `ObsidianBackup.exe` from the newest release. Each new build creates a new release (`v1.0.1`, `v1.0.2`, ...).

**Running from source** (no exe): install the requirements and run `python obsidian_backup.py`.

## Project files

| File | Purpose |
|---|---|
| `obsidian_backup.py` | The whole app (interface and backup logic) |
| `requirements.txt` | Python dependency (`boto3`) |
| `build_windows.bat` | Double-click script that builds the exe on Windows |
| `build-exe.yml` | GitHub Actions workflow that builds the exe in the cloud |

## Good to know

- **Where settings are saved:** `%APPDATA%\ObsidianBackup\config.json`. This holds your endpoint, keys, bucket name and vault list. The keys are stored as plain text, so use a token limited to one bucket and don't share that file. The exe itself contains no credentials.
- **Latest copy only:** a changed file replaces its older cloud copy (after you confirm). There is no version history.
- **Deleted notes stay in the cloud:** the app never deletes anything from your bucket. If you delete or rename a note locally, the old copy remains until you remove it yourself in the Cloudflare dashboard.
- **Unique folder names:** backups are named after the vault folder, so two vaults with the same folder name would share one cloud folder. The app blocks adding a duplicate name.
- **Empty folders** are not backed up, only files.
- **Restoring:** download the vault's folder from your bucket with the Cloudflare dashboard or any S3 tool (for example `rclone` or the AWS CLI) and copy it back to your computer.
- **Unreadable files:** files that can't be read, for example while another program has them open, are reported as failed. Closing Obsidian before a backup avoids this.
- **Free-tier usage:** each file is one write operation, so a vault with thousands of notes uses thousands of operations on a first backup. R2's free tier is generous (1 million writes per month at the time of writing), and later backups only upload changes.

## Using another S3-compatible service

Enter that service's S3 endpoint, keys and bucket in the cloud settings. Backblaze B2 endpoints such as `s3.us-west-004.backblazeb2.com` are recognized automatically. Other services should work if they support standard S3 uploads.

## Troubleshooting

| Problem | What to check |
|---|---|
| "Connection failed" when saving settings | Endpoint has no bucket name or extra path; token has Object Read & Write access to that bucket; bucket name is spelled correctly |
| Upload fails partway | Check your internet connection and run the backup again. Files that already uploaded are skipped |
| App says a vault "no longer exists" | The folder was moved or renamed. Remove it from the list and add it again |
