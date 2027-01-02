from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

from config import decrypt_password
from devices import select_pro_device


class ConfigTests(unittest.TestCase):
    def test_fernet_password_round_trip(self) -> None:
        key = Fernet.generate_key()
        encrypted = Fernet(key).encrypt("local-test-password".encode()).decode()
        with patch.dict(os.environ, {"MI_KEY": key.decode()}):
            self.assertEqual(
                decrypt_password({"password_enc": encrypted}),
                "local-test-password",
            )


class DeviceTests(unittest.TestCase):
    def test_selects_named_pro_device(self) -> None:
        speaker = {"name": "Living Room Pro", "deviceID": "test-id"}
        self.assertIs(select_pro_device([{"name": "Mini", "deviceID": "x"}, speaker]), speaker)

    def test_preferred_device_name_is_used(self) -> None:
        first = {"name": "Office Pro", "deviceID": "a"}
        second = {"name": "Living Room Pro", "deviceID": "b"}
        self.assertIs(select_pro_device([first, second], "Living Room Pro"), second)


if __name__ == "__main__":
    unittest.main()
