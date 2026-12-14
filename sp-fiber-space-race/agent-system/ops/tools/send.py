"""Send one batch of orders given as JSON, with the shared lock. Usage: python ops/tools/send.py KEY '[{"kind": ...}]'"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.act import act
if __name__ == "__main__": act(sys.argv[1], json.loads(sys.argv[2]))
