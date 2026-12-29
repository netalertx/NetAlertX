import os
import unittest
from unittest.mock import patch

from server.auth.ldap_provider import LdapProvider


class TestLdapProviderEnv(unittest.TestCase):
    @patch("server.auth.ldap_provider.get_setting_values_fresh")
    @patch.dict(os.environ, {}, clear=True)
    def test_read_config_no_env(self, mock_get_settings):
        """Test that settings are read from the database if no ENV is set."""
        mock_get_settings.side_effect = lambda keys, defaults=None, use_cache=True: {
            k: {
                "LDAP_server": "db.example.com",
                "LDAP_port": "3890",
                "LDAP_use_ssl": "true",
                "LDAP_tls_verify_cert": "1",
                "LDAP_disable_local_admin": "false"
            }.get(k) for k in keys
        }

        provider = LdapProvider()
        cfg = provider._read_config()

        self.assertEqual(cfg["server"], "db.example.com")
        self.assertEqual(cfg["port"], 3890)
        self.assertEqual(cfg["use_ssl"], True)
        self.assertEqual(cfg["tls_verify_cert"], True)
        self.assertEqual(cfg["disable_local_admin"], False)

    @patch("server.auth.ldap_provider.get_setting_values_fresh")
    @patch.dict(os.environ, {
        "LDAP_SERVER": "env.example.com",
        "LDAP_PORT": "6360",
        "LDAP_USE_SSL": "false",
        "LDAP_TLS_VERIFY_CERT": "0",
        "LDAP_DISABLE_LOCAL_ADMIN": "true",
        "LDAP_BIND_DN": "cn=admin,dc=env,dc=com",
        "LDAP_BIND_PASSWORD": "envpassword"
    }, clear=True)
    def test_read_config_with_env(self, mock_get_settings):
        """Settings always come from get_setting_values_fresh() (app.conf), env vars are ignored."""
        mock_get_settings.side_effect = lambda keys, defaults=None, use_cache=True: {
            k: {
                "LDAP_server": "db.example.com",
                "LDAP_port": "3890",
                "LDAP_use_ssl": "true",
                "LDAP_tls_verify_cert": "1",
                "LDAP_disable_local_admin": "false",
                "LDAP_bind_dn": "cn=dbadmin,dc=db,dc=com",
                "LDAP_bind_password": "dbpassword"
            }.get(k) for k in keys
        }

        provider = LdapProvider()
        cfg = provider._read_config()

        self.assertEqual(cfg["server"], "db.example.com")
        self.assertEqual(cfg["port"], 3890)
        self.assertEqual(cfg["use_ssl"], True)
        self.assertEqual(cfg["tls_verify_cert"], True)
        self.assertEqual(cfg["disable_local_admin"], False)
        self.assertEqual(cfg["bind_dn"], "cn=dbadmin,dc=db,dc=com")
        # bind_password now reads from get_setting_values_fresh(), not env vars
        self.assertEqual(cfg["bind_password"], "dbpassword")


if __name__ == '__main__':
    unittest.main()
