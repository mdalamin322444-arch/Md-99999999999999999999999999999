"""সব টেস্ট নিরাপদে চালায়: আসল bot.db ছুঁয়ে না, সাময়িক (in-memory) ডাটাবেসে।
ব্যবহার:  python run_tests.py
"""
import os
import sys
import unittest

os.environ["DB_PATH"] = ":memory:"

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.discover(os.path.dirname(os.path.abspath(__file__)))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
