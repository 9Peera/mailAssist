# Changelog

## 1.1.0
- Adding an account now starts with one field: your e-mail address.
- Gmail, Yahoo and iCloud: copy the app password on the provider's page and MailAssist picks it up, returns to its window and waits for Enter. The clipboard is read only while that window is open, and cleared afterwards.
- Browser sign-in is one button, which also tests and saves the account.
- Mail at an organisation with known servers asks only for the password.
- Import or export settings. The file never contains passwords.
- Make a sign-in file for an organisation, so that its people need no servers or Client ID of their own.

## 1.0.3
- Step-by-step help for every provider in the account window: press F1. Buttons open the right pages.
- A normal Google password is recognised and never sent; the steps for an app password are offered instead.
- Diagnostics show who issued the server's certificate.

## 1.0.2
- When a sign-in is refused, the server's own answer, the user name sent and advice for that provider are shown.
- Servers that accept only the LOGIN command, or only the part of the address before @, now work.
- Domains at Google Workspace or Microsoft 365 are sent to the browser sign-in, even when Other was chosen.

## 1.0.1
- Connections no longer fail with "Basic Constraints of CA cert not marked critical" where an antivirus program, a company network or an older mail server uses such a certificate. The certificate's trust and server name are still checked.

## 1.0.0
- First public release: Gmail, Google Workspace, Outlook.com, Microsoft 365, Yahoo, iCloud and other IMAP mail in one keyboard-driven window.
- Offline reading, unified inbox, search, undo, undo send, templates, labels, rules, automatic replies, invitations, one-time codes and warnings about fraud.
- Automatic checks stop after a refused sign-in, so that the provider does not lock the account.
- Diagnostics without personal data can be copied from the settings.

## 0.3.0
- Warnings about signs of fraud, with the reason.
- Meeting invitations can be read and answered.
- Message templates, Gmail labels and Outlook categories, important people and quiet hours.
- Automatic replies and rules kept by Google and Microsoft.
- One command copies the latest one-time code; another unsubscribes from newsletters.

## 0.2.0
- Microsoft accounts use Microsoft Graph: reading, sending, folders and search work without IMAP or SMTP.
- Unified inbox and search across all accounts.
- Select several messages and move, delete, star or mark them together.
- Undo with Ctrl+Z.
- New mail alerts with a sound and speech, and a choice of how often to check.

## 0.1.0
First test version: accounts, reading, writing, search, attachments, offline mail and undo send.
