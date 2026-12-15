"""Rebuild only the deterministic seed. Use the reset endpoint to initialize runtime."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
if __name__ == '__main__':
    db.swap(db.SEED, db.build)
