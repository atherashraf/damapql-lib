# DAMapQL OTP & Password Retrieval — Command Sequence

Run these commands from your project root directory (adjusting `--application_code`, `--code`, and `--username` to match your setup).

---

## 1. Generate Encryption Key (once per environment)

Generate the encryption key and add it to `.env`:

```bash
python -m app.damapql.manage generate_crypto_key
```

Copy the generated key into your `.env` as:

```
DAMAPQL_OTP_ENCRYPTION_KEY=...
```

---

## 2. Create the Authenticator & Generate QR Code PNG

The QR code PNG is saved under `otp_enrollment/<APP>_<CODE>_otp.png` by default.

```bash
python -m app.damapql.manage create_otp_authenticator --application_code DAMAPQL --code SECOPS --name "DAMapQL Security Ops"
```

---

## 3. Verify & Activate the Authenticator

Scan the generated QR PNG in Google Authenticator, then verify and activate the authenticator:

```bash
python -m app.damapql.manage verify_otp_authenticator --application_code DAMAPQL --code SECOPS
```

> Enter the 6-digit code from your phone when prompted.

---

## 4. Recover / Re-export the QR PNG Later (Optional)

Re-export the QR PNG without rotating the secret:

```bash
python -m app.damapql.manage regenerate_otp_qr --application_code DAMAPQL --code SECOPS
```

> Type `EXPORT` when prompted, scan, and delete the PNG afterward.

---

## 5. Run `get_user_password` with TOTP Verification

```bash
python -m app.damapql.manage get_user_password --username "admin" --application_code DAMAPQL --code SECOPS
```

The command prompts for your 6-digit Google Authenticator code first, validates and consumes that step, and only then decrypts and logs the user's password.