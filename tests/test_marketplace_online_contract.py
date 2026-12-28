"""Check online catalog and generated offline layout are consistent."""
import json,unittest,tempfile
from pathlib import Path
from scripts.build_marketplace import build_marketplace
ROOT=Path(__file__).resolve().parents[1]
class MarketplaceOnlineContract(unittest.TestCase):
    def test_online_and_local_sources(self):
        catalog=json.loads((ROOT/"marketplace.json").read_text())
        entry=catalog["plugins"][0]
        plugin=json.loads((ROOT/".zcode-plugin/plugin.json").read_text())
        self.assertEqual(catalog["name"],"cmos-studio-market")
        self.assertEqual(entry["name"],plugin["name"])
        self.assertEqual(entry["version"],plugin["version"])
        self.assertEqual(entry["source"],{"source":"github","repo":"valiantliu2006/cmos-studio","ref":"main"})
        # Current ZCode resolution prefers a Claude marketplace when present.
        self.assertFalse((ROOT/".claude-plugin/marketplace.json").exists())
        with tempfile.TemporaryDirectory() as td:
            dest=Path(td)/"offline"
            build_marketplace(dest)
            local=json.loads((dest/"marketplace.json").read_text())
            le=local["plugins"][0]
            self.assertEqual(local["name"],catalog["name"])
            self.assertEqual(le["version"],entry["version"])
            self.assertEqual(le["source"],"./plugins/cmos-studio")
            mp=json.loads((dest/le["source"] /".zcode-plugin/plugin.json").read_text())
            self.assertEqual(mp["version"],le["version"])
