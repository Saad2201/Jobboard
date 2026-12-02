# SFCC jobs

[Open SFCC jobs](https://saad2201.github.io/Jobboard/)

The board lists Karnataka-based and fully India-remote roles in one scrollable column. Each card has an application link, applied checkbox, save button and private notes. GitHub Actions refreshes public employer feeds every 15 minutes.

## Phone and laptop

Unlock the board with the same board password on both devices. **Device sync** shows the connection status. Existing local records merge into a configured Supabase project on unlock. Changes sync after editing, when the board regains focus, when the network reconnects and every 30 seconds while visible. The board keeps encrypted local copies and retries when a device comes back online. Separate fields merge independently. If both devices change the same field offline, the edit with the later timestamp wins.

### Connect a Supabase project

1. Open **Device sync** on the unlocked board. Enter the project's HTTPS URL and publishable key from the Supabase Connect dialog.
2. Choose **Copy setup SQL**. Run it once in that project's SQL Editor. It creates the private tracker table and the password-authorized sync function. Running the setup again preserves the existing tracker.
3. Choose **Connect sync** and look for **Synced to Supabase**. Use the same URL and publishable key on the second device. A maintainer can set `url` and `key` in `site/sync-config.json` to preconfigure all devices on the next deployment.

Only the public project URL and publishable key belong in the configuration. The browser encrypts personal tracker records before uploading and derives a separate project-specific sync credential when the board is unlocked. Supabase stores the encrypted tracker and a verifier. The personal tracker, password and sync credential stay out of GitHub. Encrypted backup files and manual transfer links remain available under **Phone & laptop**.
