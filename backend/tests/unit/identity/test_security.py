from ad_ops.domains.identity.security import Argon2idPasswordVerifier, HmacTokenProtector


def test_passwords_use_argon2id_and_verify_without_plaintext_storage() -> None:
    passwords = Argon2idPasswordVerifier()

    password_hash = passwords.hash("correct horse battery staple")

    assert password_hash.startswith("$argon2id$")
    assert "correct horse battery staple" not in password_hash
    assert passwords.verify(password_hash, "correct horse battery staple")
    assert not passwords.verify(password_hash, "wrong password")


def test_session_tokens_are_random_and_stored_as_keyed_digests() -> None:
    protector = HmacTokenProtector("a-test-key-with-at-least-thirty-two-bytes")

    first = protector.issue()
    second = protector.issue()

    assert first != second
    assert first not in protector.digest(first)
    assert protector.equals_digest(first, protector.digest(first))
    assert not protector.equals_digest(second, protector.digest(first))
