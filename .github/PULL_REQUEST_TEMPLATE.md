**What this changes**

**Checks**
- [ ] `python3 -m ruff check .`
- [ ] `python3 -m coverage run -m unittest discover -s tests -t .`
- [ ] `python3 tools/release_check.py`
- [ ] A fix comes with a test in `tests/test_regressions.py`
- [ ] No packs, crawl output, keys, or certificates in the change
- [ ] Docs updated for any flag, command, or behavior change
