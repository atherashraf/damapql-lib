
from __future__ import annotations
"""
crypto = CryptoUtils()

# Manifest signing
signature = crypto.sign(
    manifest_content,
    purpose="plra:editing-manifest:v1",
)

# Manifest verification
is_valid = crypto.verify_signature(
    manifest_content,
    signature,
    purpose="plra:editing-manifest:v1",
)

# Checkout token
token = crypto.generate_token()

# Store only the hash in PostgreSQL
token_hash = crypto.hash_token(token)

# Verify token during upload
is_valid_token = crypto.verify_token(
    token,
    token_hash,
)

# Shapefile checksum
file_checksum = crypto.sha256_file(
    "parcels.shp"
)

# ZIP package checksum
package_checksum = crypto.sha256(
    package_content
)
"""
import base64
import hashlib
import hmac
import os
import secrets

from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from dotenv import load_dotenv

from app.damapql.dch_settings import (
    DCH_BASE_DIR,
    DCH_CRYPTO_KEY,
)


env_path = os.path.join(DCH_BASE_DIR, ".env")
load_dotenv(env_path)


class CryptoUtils:
    """
    Common cryptographic utilities for DAMapQL.

    Responsibilities:
        - Fernet encryption and decryption.
        - URL-safe Base64 decoding.
        - Purpose-specific key derivation using HKDF.
        - HMAC-SHA256 signing and verification.
        - Cryptographically secure token generation.
        - Token hashing and verification.
        - SHA-256 content and file checksums.

    Existing Fernet-encrypted data remains compatible
    provided the original DCH_CRYPTO_KEY is retained.
    """

    # ========================================================
    # Initialization
    # ========================================================

    def __init__(self):
        self.encode_scheme = "utf-8"

        key = DCH_CRYPTO_KEY

        self.fernet_key = key.encode(
            self.encode_scheme
        )

    # ========================================================
    # Internal Utilities
    # ========================================================

    @staticmethod
    def _to_bytes(value: str | bytes) -> bytes:
        """
        Convert a string or bytes value into bytes.
        """

        if isinstance(value, str):
            return value.encode("utf-8")

        if isinstance(value, bytes):
            return value

        raise TypeError(
            "Input must be a string or bytes."
        )

    # ========================================================
    # Base64 Utilities
    # ========================================================

    def decode_base64_urlsafe(self, txt: str) -> bytes:
        """
        Decode a URL-safe Base64 string.

        Automatically restores missing Base64 padding.
        """

        padding_needed = 4 - (len(txt) % 4)

        if padding_needed and padding_needed != 4:
            txt += "=" * padding_needed

        return base64.urlsafe_b64decode(txt)

    # ========================================================
    # Fernet Encryption — Backward Compatible
    # ========================================================

    def encrypt_txt(
        self,
        txt: str,
        fernet_key: str | bytes | None = None,
    ) -> str:
        """
        Encrypt text using Fernet authenticated encryption.

        Uses the existing DCH_CRYPTO_KEY unless a custom
        Fernet key is provided.
        """

        if not isinstance(txt, str):
            raise TypeError(
                "Input must be a string."
            )

        fernet_key = (
            self.fernet_key
            if fernet_key is None
            else self._to_bytes(fernet_key)
        )

        cipher_suite = Fernet(fernet_key)

        encrypted_bytes = cipher_suite.encrypt(
            txt.encode(self.encode_scheme)
        )

        return encrypted_bytes.decode(
            self.encode_scheme
        )

    # ========================================================
    # Fernet Decryption — Backward Compatible
    # ========================================================

    def decrypt_txt(
        self,
        txt: str,
        fernet_key: str | bytes | None = None,
    ) -> str:
        """
        Decrypt and authenticate Fernet-encrypted text.

        Compatible with previously encrypted values
        generated using the same Fernet key.
        """

        if not isinstance(txt, str):
            raise TypeError(
                "Input must be a string."
            )

        fernet_key = (
            self.fernet_key
            if fernet_key is None
            else self._to_bytes(fernet_key)
        )

        cipher_suite = Fernet(fernet_key)

        decrypted_bytes = cipher_suite.decrypt(
            txt.encode(self.encode_scheme)
        )

        return decrypted_bytes.decode(
            self.encode_scheme
        )

    # ========================================================
    # Key Generation
    # ========================================================

    @staticmethod
    def generate_fernet_key() -> str:
        """
        Generate a new Fernet-compatible encryption key.

        Do not use this method to replace an existing
        application key without a key migration strategy.
        """

        return Fernet.generate_key().decode("utf-8")

    # ========================================================
    # Purpose-Specific Key Derivation
    # ========================================================

    def derive_key(
        self,
        purpose: str,
        length: int = 32,
    ) -> bytes:
        """
        Derive a purpose-specific cryptographic key from
        the existing DCH_CRYPTO_KEY using HKDF-SHA256.

        This method does not modify the existing Fernet key.

        The same master key and purpose always produce
        the same derived key.
        """

        if not isinstance(purpose, str) or not purpose.strip():
            raise ValueError(
                "Key derivation purpose is required."
            )

        if length <= 0:
            raise ValueError(
                "Derived key length must be positive."
            )

        # Validate the existing Fernet key.
        Fernet(self.fernet_key)

        # Fernet keys contain 32 URL-safe Base64-encoded
        # random bytes.
        master_key = base64.urlsafe_b64decode(
            self.fernet_key
        )

        kdf = HKDF(
            algorithm=hashes.SHA256(),
            length=length,
            salt=None,
            info=f"DAMapQL:{purpose}".encode(
                self.encode_scheme
            ),
        )

        return kdf.derive(master_key)

    # ========================================================
    # HMAC-SHA256 Signing
    # ========================================================

    def sign(
        self,
        content: str | bytes,
        *,
        purpose: str = "signature:v1",
    ) -> str:
        """
        Generate an HMAC-SHA256 authentication signature.

        A purpose-specific key is derived from the
        existing master key.

        Returns:
            A 64-character hexadecimal signature.
        """

        signing_key = self.derive_key(
            purpose=purpose
        )

        return hmac.new(
            signing_key,
            self._to_bytes(content),
            hashlib.sha256,
        ).hexdigest()

    # ========================================================
    # HMAC-SHA256 Signature Verification
    # ========================================================

    def verify_signature(
        self,
        content: str | bytes,
        signature: str,
        *,
        purpose: str = "signature:v1",
    ) -> bool:
        """
        Verify an HMAC-SHA256 authentication signature.

        Uses constant-time comparison to reduce
        timing-related information leakage.
        """

        if not isinstance(signature, str):
            return False

        expected_signature = self.sign(
            content,
            purpose=purpose,
        )

        return hmac.compare_digest(
            expected_signature.encode("ascii"),
            signature.strip().encode("utf-8"),
        )

    # ========================================================
    # Secure Token Generation
    # ========================================================

    @staticmethod
    def generate_token(
        nbytes: int = 32,
    ) -> str:
        """
        Generate a cryptographically secure URL-safe token.

        Suitable for:
            - Editing sessions.
            - Checkout authorization.
            - Temporary access credentials.
            - Single-use application tokens.

        Token expiry, revocation and consumption must be
        managed by the calling application.
        """

        if nbytes < 32:
            raise ValueError(
                "Token must contain at least "
                "32 random bytes."
            )

        return secrets.token_urlsafe(nbytes)

    # ========================================================
    # SHA-256 Content Hashing
    # ========================================================

    @classmethod
    def sha256(
        cls,
        content: str | bytes,
    ) -> str:
        """
        Calculate the SHA-256 hash of text or binary content.

        Returns:
            A 64-character hexadecimal hash.
        """

        return hashlib.sha256(
            cls._to_bytes(content)
        ).hexdigest()

    # ========================================================
    # SHA-256 Hash Verification
    # ========================================================

    @classmethod
    def verify_hash(
        cls,
        content: str | bytes,
        expected_hash: str,
    ) -> bool:
        """
        Verify content against an expected SHA-256 hash.
        """

        if not isinstance(expected_hash, str):
            return False

        actual_hash = cls.sha256(content)

        return hmac.compare_digest(
            actual_hash.encode("ascii"),
            expected_hash.strip().encode("utf-8"),
        )

    # ========================================================
    # Token Hashing
    # ========================================================

    @classmethod
    def hash_token(
        cls,
        token: str,
    ) -> str:
        """
        Hash a high-entropy authorization token.

        Store this hash in the database instead of
        persisting the original token.

        This method is not intended for hashing
        human-generated passwords.
        """

        if not isinstance(token, str) or not token:
            raise ValueError(
                "A non-empty token is required."
            )

        return cls.sha256(token)

    # ========================================================
    # Token Verification
    # ========================================================

    @classmethod
    def verify_token(
        cls,
        token: str,
        stored_token_hash: str,
    ) -> bool:
        """
        Verify a submitted token against its stored hash.

        This verifies token identity only. The application
        must separately validate ownership, task state,
        revocation and consumption.
        """

        if not isinstance(token, str) or not token:
            return False

        if not isinstance(stored_token_hash, str):
            return False

        return cls.verify_hash(
            token,
            stored_token_hash,
        )

    # ========================================================
    # SHA-256 File Hashing
    # ========================================================

    @staticmethod
    def sha256_file(
        file_path: str | Path,
        chunk_size: int = 1024 * 1024,
    ) -> str:
        """
        Calculate a file's SHA-256 checksum.

        Reads the file in chunks to avoid loading the
        entire file into memory.

        Suitable for large geospatial datasets,
        GeoParquet files and ZIP packages.
        """

        if chunk_size <= 0:
            raise ValueError(
                "Chunk size must be positive."
            )

        file_path = Path(file_path)

        if not file_path.is_file():
            raise FileNotFoundError(file_path)

        digest = hashlib.sha256()

        with file_path.open("rb") as file:

            while chunk := file.read(chunk_size):
                digest.update(chunk)

        return digest.hexdigest()

    # ========================================================
    # File Integrity Verification
    # ========================================================

    @classmethod
    def verify_file(
        cls,
        file_path: str | Path,
        expected_hash: str,
    ) -> bool:
        """
        Verify a file against an expected SHA-256 checksum.
        """

        if not isinstance(expected_hash, str):
            return False

        actual_hash = cls.sha256_file(
            file_path
        )

        return hmac.compare_digest(
            actual_hash.encode("ascii"),
            expected_hash.strip().encode("utf-8"),
        )


# ============================================================
# Self-Test
# ============================================================

if __name__ == "__main__":

    crypto = CryptoUtils()

    # --------------------------------------------------------
    # 1. Existing Fernet encryption and decryption
    # --------------------------------------------------------

    original_text = "DAMapQL-CryptoUtils-Test"

    encrypted_text = crypto.encrypt_txt(
        original_text
    )

    decrypted_text = crypto.decrypt_txt(
        encrypted_text
    )

    assert decrypted_text == original_text

    print("Fernet encryption/decryption : PASSED")

    # --------------------------------------------------------
    # 2. Custom Fernet key
    # --------------------------------------------------------

    custom_key = crypto.generate_fernet_key()

    encrypted_text = crypto.encrypt_txt(
        original_text,
        fernet_key=custom_key,
    )

    assert crypto.decrypt_txt(
        encrypted_text,
        fernet_key=custom_key,
    ) == original_text

    print("Custom Fernet key            : PASSED")

    # --------------------------------------------------------
    # 3. Deterministic key derivation
    # --------------------------------------------------------

    key1 = crypto.derive_key(
        "plra:editing-manifest:v1"
    )

    key2 = crypto.derive_key(
        "plra:editing-manifest:v1"
    )

    assert key1 == key2

    print("Deterministic key derivation : PASSED")

    # --------------------------------------------------------
    # 4. Purpose-specific key separation
    # --------------------------------------------------------

    key3 = crypto.derive_key(
        "damapql:another-purpose:v1"
    )

    assert key1 != key3

    print("Purpose-specific keys        : PASSED")

    # --------------------------------------------------------
    # 5. HMAC signing and verification
    # --------------------------------------------------------

    content = '{"task_id":125,"user_id":25}'

    purpose = "plra:editing-manifest:v1"

    signature = crypto.sign(
        content,
        purpose=purpose,
    )

    assert crypto.verify_signature(
        content,
        signature,
        purpose=purpose,
    )

    print("HMAC signing/verification    : PASSED")

    # --------------------------------------------------------
    # 6. Detect modified content
    # --------------------------------------------------------

    modified_content = (
        '{"task_id":125,"user_id":999}'
    )

    assert not crypto.verify_signature(
        modified_content,
        signature,
        purpose=purpose,
    )

    print("Modified content detection   : PASSED")

    # --------------------------------------------------------
    # 7. Reject incorrect signing purpose
    # --------------------------------------------------------

    assert not crypto.verify_signature(
        content,
        signature,
        purpose="another-purpose:v1",
    )

    print("Incorrect purpose detection  : PASSED")

    # --------------------------------------------------------
    # 8. Token generation and verification
    # --------------------------------------------------------

    token = crypto.generate_token()

    token_hash = crypto.hash_token(token)

    assert crypto.verify_token(
        token,
        token_hash,
    )

    assert not crypto.verify_token(
        "invalid-token",
        token_hash,
    )

    print("Token generation/verification: PASSED")

    # --------------------------------------------------------
    # 9. SHA-256 content hashing
    # --------------------------------------------------------

    content_hash = crypto.sha256(
        original_text
    )

    assert crypto.verify_hash(
        original_text,
        content_hash,
    )

    assert not crypto.verify_hash(
        "modified-text",
        content_hash,
    )

    print("SHA-256 content verification : PASSED")

    # --------------------------------------------------------
    # 10. File integrity verification
    # --------------------------------------------------------

    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as temp_directory:

        test_file = Path(
            temp_directory
        ) / "crypto_test.txt"

        test_file.write_text(
            original_text,
            encoding="utf-8",
        )

        file_hash = crypto.sha256_file(
            test_file
        )

        assert crypto.verify_file(
            test_file,
            file_hash,
        )

        test_file.write_text(
            "Modified file content",
            encoding="utf-8",
        )

        assert not crypto.verify_file(
            test_file,
            file_hash,
        )

    print("File integrity verification  : PASSED")

    print("\nAll CryptoUtils self-tests passed.")

