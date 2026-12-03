Obsidian Vault Backup

A small Windows app that backs up your Obsidian vaults to the cloud with a few clicks. Pick your vault folders, press a button, and each vault is zipped and uploaded to Cloudflare R2 (10 GB free). If a backup with the same name already exists, the app asks before overwriting it.

It ships as a single .exe file with no installation.

Features
Pick one or more vault folders with a normal folder-picker dialog
Remembers your vaults and cloud settings between runs
Zips each vault, including the .obsidian folder (plugins, themes, settings)
Uploads to Cloudflare R2 with a progress bar
Asks "Overwrite?" if the backup already exists in the cloud, showing its size and last-updated time
Keeps going if one vault fails, and reports which ones succeeded
Works with any S3-compatible storage (for example Backblaze B2), not only R2
Quick start
1. Set up Cloudflare R2 (one time)
In the Cloudflare dashboard, go to R2 and create a bucket. Keep it private.
Go to R2 → Manage API tokens and create a token with Object Read & Write permission, ideally limited to that bucket.
Copy the Access Key ID and Secret Access Key. The secret is shown only once.
Copy your S3 API endpoint from R2 → your bucket → Settings. It looks like https://<account-id>.r2.cloudflarestorage.com. Don't add the bucket name to the end.

R2's free tier includes 10 GB-month of storage, which is plenty for most text-based vaults. Check Cloudflare's pricing page for current limits.

2. Run the app

Double-click ObsidianBackup.exe. On first launch it asks for:

Field	Value
S3 endpoint	https://<account-id>.r2.cloudflarestorage.com
Access Key ID	from your R2 API token
Secret Access Key	from your R2 API token
Bucket name	the bucket you created

Click Test & save. The app checks the connection before saving.

3. Back up
Click Add vault… and choose your vault folder. Repeat for each vault.
Select the vaults to back up in the list.
Click Back up selected vaults.

Each vault is stored as obsidian-backups/<VaultFolderName>.zip in your bucket.

Windows may show a "Windows protected your PC" warning the first time, because the exe is not code-signed. Click More info → Run anyway.

Building the exe

The exe has to be built on Windows. Both methods produce a single ObsidianBackup.exe.

Option A: on a Windows PC with Python 3.10+

Put build_windows.bat, obsidian_backup.py and requirements.txt in one folder.
Double-click build_windows.bat.
Find the result in dist\ObsidianBackup.exe.

Or run the commands yourself:

pip install -r requirements.txt pyinstaller
pyinstaller --onefile --windowed --name ObsidianBackup obsidian_backup.py

Option B: with GitHub Actions (no Python needed locally)

Create a GitHub repository containing obsidian_backup.py and requirements.txt.
Add build-exe.yml at .github/workflows/build-exe.yml.
Open the Actions tab, choose Build Windows exe, and click Run workflow.
Download ObsidianBackup-windows from the run's Artifacts section.

Running from source (no exe): install the requirements and run python obsidian_backup.py.

Project files
File	Purpose
obsidian_backup.py	The whole app (interface and backup logic)
requirements.txt	Python dependency (boto3)
build_windows.bat	Double-click script that builds the exe on Windows
build-exe.yml	GitHub Actions workflow that builds the exe in the cloud
Good to know
Where settings are saved: %APPDATA%\ObsidianBackup\config.json. This holds your endpoint, keys, bucket name and vault list. The keys are stored as plain text, so use a token limited to one bucket and don't share that file. The exe itself contains no credentials.
One backup per vault: a new backup replaces the old one (after you confirm). There is no version history.
Unique folder names: backups are named after the vault folder, so two vaults with the same folder name would overwrite each other. The app blocks adding a duplicate name.
Restoring: download the zip from your bucket (Cloudflare dashboard or any S3 tool) and unzip it. The vault folder is inside.
Locked files: files that can't be read, for example while another program has them open, are skipped and reported in the log. Closing Obsidian before a backup avoids this.
Using another S3-compatible service

Enter that service's S3 endpoint, keys and bucket in the cloud settings. Backblaze B2 endpoints such as s3.us-west-004.backblazeb2.com are recognized automatically. Other services should work if they support standard S3 uploads.

Troubleshooting
Problem	What to check
"Connection failed" when saving settings	Endpoint has no bucket name or extra path; token has Object Read & Write access to that bucket; bucket name is spelled correctly
Upload fails partway	Check your internet connection and run the backup again
App says a vault "no longer exists"	The folder was moved or renamed. Remove it from the list and add it again