from __future__ import annotations

from software.system import secure_store


class SystemHelpersTests:
    def test_secure_store_unsupported_and_invalid_key_paths(self, patch_attrs) -> None:
        patch_attrs((secure_store.sys, "platform", "linux"))
        secure_store.set_secret("key", "value")
        secure_store.delete_secret("key")
        assert secure_store.read_secret("key").status == "unsupported"

        assert secure_store.read_secret("").status == "invalid_key"
        secure_store.set_secret("", "value")
        secure_store.delete_secret("")
