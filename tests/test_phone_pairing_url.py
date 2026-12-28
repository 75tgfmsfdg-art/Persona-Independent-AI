import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from cryptography import x509
from cryptography.x509.oid import NameOID

import desktop_gui


def make_test_certificate(ip_address: str) -> bytes:
    now = datetime.now(timezone.utc)
    key = Ed25519PrivateKey.generate()
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Independent AI test")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(__import__("ipaddress").ip_address(ip_address))]), critical=False)
        .sign(key, algorithm=None)
    )
    return certificate.public_bytes(serialization.Encoding.PEM)


class PhonePairingUrlTests(unittest.TestCase):
    def test_lan_qr_uses_https_ip_and_keeps_code_in_fragment(self):
        with tempfile.TemporaryDirectory() as temp:
            cert_path = Path(temp) / "server.crt"
            cert_path.write_bytes(make_test_certificate("192.168.10.24"))
            with patch.object(desktop_gui, "BASE_URL", "https://127.0.0.1:8000"), \
                 patch.object(desktop_gui, "TLS_LAN_IP", "192.168.10.24"), \
                 patch.object(desktop_gui, "TLS_CA_FILE", str(cert_path)), \
                 patch.object(desktop_gui, "TLS_CERT_FILE", str(cert_path)):
                url = desktop_gui.build_phone_pairing_url("a+b/secret")
        self.assertEqual(url, "https://192.168.10.24:8000/mobile#pair=a%2Bb%2Fsecret")
        self.assertNotIn("?", url)

    def test_lan_qr_refuses_certificate_without_wifi_ip_san(self):
        with tempfile.TemporaryDirectory() as temp:
            cert_path = Path(temp) / "server.crt"
            cert_path.write_bytes(make_test_certificate("192.168.10.25"))
            with patch.object(desktop_gui, "BASE_URL", "https://127.0.0.1:8000"), \
                 patch.object(desktop_gui, "TLS_LAN_IP", "192.168.10.24"), \
                 patch.object(desktop_gui, "TLS_CA_FILE", str(cert_path)), \
                 patch.object(desktop_gui, "TLS_CERT_FILE", str(cert_path)):
                with self.assertRaisesRegex(ValueError, "does not cover"):
                    desktop_gui.build_phone_pairing_url("safe-code")


if __name__ == "__main__":
    unittest.main()
