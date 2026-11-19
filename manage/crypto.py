"""
DAMapQL Cryptography Management Commands
========================================

Usage:
    Run commands from the project root directory.

1. Generate a Fernet encryption key:
    python -m app.damapql.manage generate_crypto_key

    Output:
        A URL-safe Base64-encoded Fernet key.

2. Generate a random hexadecimal secret key:
    python -m app.damapql.manage generate_secret_key_hex

    With custom byte length:
    python -m app.damapql.manage generate_secret_key_hex --length 64

    Notes:
        - Default length is 32 bytes.
        - 32 random bytes produce 64 hexadecimal characters.

3. Encrypt text:
    python -m app.damapql.manage encrypt_txt --txt "HelloWorld"

    With an explicit encryption key:
    python -m app.damapql.manage encrypt_txt --txt "HelloWorld" --key "YOUR_FERNET_KEY"

4. Decrypt text:
    python -m app.damapql.manage decrypt_txt --txt "ENCRYPTED_TEXT"

    With an explicit encryption key:
    python -m app.damapql.manage decrypt_txt --txt "ENCRYPTED_TEXT" --key "YOUR_FERNET_KEY"

Security Notes:
    - Never commit encryption keys to Git.
    - Avoid passing sensitive plaintext or keys as CLI arguments,
      because they may appear in shell history or process listings.
    - Encryption and decryption must use the same key.
    - The CryptoUtils implementation determines how default keys
      are loaded and used.
    - Command-specific help:
        python -m app.damapql.manage encrypt_txt --help
"""
import binascii
import os

from cryptography.fernet import Fernet

from app.damapql.utils.crypto import CryptoUtils


def generate_crypto_key():
    print(Fernet.generate_key().decode())


def generate_secret_key_hex(length: int = 32):
    print(binascii.hexlify(os.urandom(int(length))).decode())


def encrypt_txt(txt: str, key: str = None):
    """Encrypt a string using CryptoUtils."""
    print(CryptoUtils().encrypt_txt(txt, key))


def decrypt_txt(txt: str, key: str = None):
    """Decrypt an encrypted string using CryptoUtils."""
    print(CryptoUtils().decrypt_txt(txt, key))

