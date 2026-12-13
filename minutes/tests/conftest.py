import sys
from pathlib import Path

# テスト同士でヘルパー（FakeRunner など）を import できるようにする
sys.path.insert(0, str(Path(__file__).parent))
