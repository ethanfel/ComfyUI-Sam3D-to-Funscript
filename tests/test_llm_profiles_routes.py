import tempfile
import unittest
from pathlib import Path
import importlib
import sys
import types
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer


class ProfileAssetTests(unittest.IsolatedAsyncioTestCase):
    async def test_profile_module_is_served_by_real_application_routes(self):
        with tempfile.TemporaryDirectory() as root:
            package=types.ModuleType('llm_profile_fixture')
            package.__path__=[str(Path(__file__).resolve().parents[1])]
            folders=types.ModuleType('folder_paths')
            folders.get_output_directory=lambda: str(Path(root)/'output')
            folders.get_user_directory=lambda: str(Path(root)/'user')
            server=types.ModuleType('server')
            server.PromptServer=types.SimpleNamespace(instance=types.SimpleNamespace(routes=web.RouteTableDef()))
            with patch.dict(sys.modules,{'llm_profile_fixture':package,'folder_paths':folders,'server':server}):
                try:
                    importlib.import_module('llm_profile_fixture.routes').register_routes()
                    app=web.Application()
                    app.add_routes(server.PromptServer.instance.routes)
                    async with TestClient(TestServer(app)) as client:
                        response=await client.get('/sam3d_funscript/assets/llm-profiles.mjs')
                        self.assertEqual(response.status,200)
                        self.assertIn('export function bindProfiles',await response.text())
                        for name in ('folder-foley.mjs','folder-variants.mjs'):
                            response=await client.get('/sam3d_funscript/assets/'+name)
                            self.assertEqual(response.status,200)
                            self.assertIn("from './llm-profiles.mjs'",await response.text())
                finally:
                    for key in list(sys.modules):
                        if key.startswith('llm_profile_fixture'):sys.modules.pop(key,None)
