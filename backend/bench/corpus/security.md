# Account and security

## Passwords
Passwords must be at least 12 characters. We never store passwords in plain text; they are hashed with Argon2. If you forget your password, use "Forgot password" on the sign-in page and we will email a reset link that expires after 30 minutes.

## Two-step verification
You can protect your account with an authenticator app (TOTP) or a hardware security key (WebAuthn/FIDO2). SMS codes are not offered because they can be intercepted. When you turn on two-step verification you receive ten single-use backup codes; store them somewhere safe.

## Lost access to your second factor
If you lose your phone and your backup codes, contact support from the email address on the account. For your safety, recovery takes 72 hours and we notify every device that is signed in, so a real owner can stop a takeover attempt.

## Encryption
Notes are encrypted in transit with TLS 1.3 and at rest with AES-256. Business workspaces can turn on end-to-end encrypted notebooks; for those notebooks, Lumen staff cannot read the content and cannot recover it if every member loses their keys.

## Active sessions
Settings > Security lists every signed-in device with its location and last activity. You can sign out any device remotely. Sessions on the web expire after 30 days without activity.
