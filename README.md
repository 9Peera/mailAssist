# MailAssist 1.1.0

E-mail from many providers in one keyboard-driven window. Needs NVDA 2026.1 or later.

## Getting started
- Press NVDA+Windows+M then Shift+A, press Add and type your address.
- MailAssist finds the provider. For other domains it sends only the domain (the part after @) to Google DNS, the domain's own server and Thunderbird.
- The next window asks only for what your provider needs. It tests the account before saving it.
- F1 reads the steps for your provider. Detailed settings has everything else, such as your name, signature and servers.

## Personal Gmail
- Turn on 2-Step Verification for the Google account.
- Press Open the page, type the name MailAssist and press Create.
- Copy the 16-letter password. MailAssist picks it up, returns to its window and waits for Enter.
- If nothing happens, go back to MailAssist and paste the password. Spaces do not matter.

## Google Workspace
- You need an OAuth Client ID of type Desktop app from https://console.cloud.google.com
- If DriveAssist already has one, MailAssist uses it by itself. Enable the Gmail API in the same project.
- Set Audience to Internal when the project belongs to your organisation. An External project in Testing asks you to sign in again every 7 days.
- Your administrator may need to turn on IMAP or allow the app.

## Outlook.com, Hotmail and Microsoft 365
- You need a Client ID from https://entra.microsoft.com; Microsoft requires the app to be registered in a directory.
- App registrations, New registration, name it MailAssist.
- Supported account types: any organisational directory and personal Microsoft accounts.
- Redirect URI: Public client/native, `http://localhost`
- Paste the Application (client) ID. No client secret is needed.
- Since 0.2 MailAssist uses Microsoft Graph, so IMAP and SMTP need not be turned on.
- Organisations: an administrator may have to approve the app.
- Microsoft accounts added in 0.1: open Manage accounts, press Edit and sign in once more.

## Yahoo and iCloud
- Press Open the page, create an app password and copy it. MailAssist picks it up as it does for Gmail.

## Moving to another computer, and organisations
- In Manage accounts, press Import or export.
- **Export my settings:** accounts, signatures, templates, important people and options. Passwords are never included. The file is not encrypted, so keep it safe.
- After importing, choose each account and press Edit to sign in.
- **Make a sign-in file for people in my organisation:** contains the domain, its servers and the Client ID, without your address. People who import it only type their address and sign in.
- Import only files from someone you trust: your password goes to the servers in the file. They are read out before you agree.

## Keys
### Press NVDA+Windows+M, then
- **I**: inbox
- **U**: summary of unread mail in every account
- **1 to 9**: read that latest message at once
- **N**: new message
- **F**: search
- **S**: check for mail now
- **A**: next account
- **Shift+A**: manage accounts
- **D**: drafts on this computer
- **O**: outbox
- **Z**: undo the latest send
- **C**: check for mail and copy the latest one-time code
- **H**: this list
- **Escape**: cancel

### In the message list
- **Enter**: open
- **Space**: hear the text without opening it or marking it as read
- **Delete**: move to Trash
- **Ctrl+R**: reply
- **Ctrl+Shift+R**: reply all
- **Ctrl+F**: forward
- **Ctrl+U**: read or unread
- **Ctrl+G**: add or remove a star
- **Ctrl+Shift+A**: archive
- **Ctrl+Shift+V**: move to a folder
- **Ctrl+Shift+J**: move to Spam
- **Ctrl+Shift+L**: Gmail labels or Outlook categories
- **Ctrl+Shift+P**: add or remove the sender as an important person
- **Ctrl+Shift+U**: unsubscribe
- **Applications key**: every command, including rules for a sender and automatic replies
- **Ctrl+N**: new message
- **Ctrl+E**: search
- **Backspace**: leave the search results
- **Shift+arrows, Ctrl+Space, Ctrl+A**: select several messages, then move, delete, star or mark them together
- **Ctrl+Z**: undo a move, delete, star or read mark
- **F5**: refresh
- **Ctrl+F5**: load older messages
- **Ctrl+1, Ctrl+2, Ctrl+3**: account, folder, message list
- **Escape**: close

### In the reading window
- **Ctrl+Page Down, Ctrl+Page Up**: next or previous message
- **Ctrl+Q**: show or hide earlier messages
- **Ctrl+T**: attachments
- **Ctrl+L**: links
- **Ctrl+H**: HTML view
- **Ctrl+I**: answer a meeting invitation
- **Ctrl+D**: delete
- **Ctrl+Shift+L, Ctrl+Shift+P, Ctrl+Shift+U**: labels, important person, unsubscribe
- **Ctrl+R, Ctrl+Shift+R, Ctrl+F**: reply, reply all, forward

### In the writing window
- **Ctrl+Enter**: send
- **Ctrl+K**: choose a contact
- **Ctrl+Shift+A**: attach files
- **Ctrl+T**: message templates
- **Ctrl+S**: save the draft
- **Escape**: save the draft and close
## More features
- **Warnings:** when a message shows signs of fraud, the reading window begins with Careful and the reason. A message without a warning can still be a scam.
- **Invitations:** times are shown in this computer's time. Ctrl+I answers the organizer by mail; it does not add the meeting to your calendar.
- **Templates:** {name} and {date} are filled in.
- **Important people:** new mail alerts can be limited to them in the settings.
- **Automatic replies and rules:** in the context menu of the message list. They run at the provider, even when the computer is off, and need a Google or Microsoft sign-in. Google also needs the Gmail API enabled.
- Accounts signed in before 0.3 must sign in once more to use automatic replies, rules or categories.

## Privacy and security
- Passwords, offline mail, drafts and the outbox are encrypted by Windows for your user on this computer, in `%LOCALAPPDATA%\MailAssist`
- Mail travels only between your computer and your provider.
- Pictures are never loaded, so senders cannot see that you opened a message.
- MailAssist does not run on the lock and sign-in screens.
- This version never deletes mail permanently; Delete moves it to Trash.
- Attachments you open are decrypted to a temporary folder, removed the next time NVDA starts.
- While the app password window is open, MailAssist looks at text you copy, to find the app password. Nothing else is kept, and what you copied earlier is not read. The clipboard is cleared after saving, but Windows clipboard history (Windows+V), if on, may still hold the password.
- Uninstalling does not delete the data. Remove the accounts in MailAssist first.

## If sign-in or the certificate fails
- **Application-specific password required:** the normal password was typed. Press F1 in the account window and follow the steps.
- **Certificate not valid:** an antivirus program, a company network or a wrong server name can cause this. Do not type passwords on a network you do not know.
- **Who inspects my connection?** Press Copy diagnostics in the settings and read the word after `certificate=`. For Gmail it should be Google Trust Services. The name of your antivirus program or organisation means that it can read the connection.

## Reporting a problem
- In NVDA's settings, category MailAssist, press Copy diagnostics and paste the text at https://github.com/9Peera/mailAssist/issues
- The text contains no addresses or mail text.

## Limits of this version
- New mail is checked at intervals (every 5 minutes by default), not instantly.
- Undo keeps the last 20 actions, until NVDA closes or an account is edited.
- The unified view covers inboxes only.
- Offline mail covers the inbox, up to 2 megabytes each; larger messages load when opened.
- Messages are sent as plain text.

## Licence
GPL 2. `imaplib` and `smtplib` are copied from CPython 3.13 under the PSF licence.
