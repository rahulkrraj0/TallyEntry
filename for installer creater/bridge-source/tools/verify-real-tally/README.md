# Verify the new read endpoints against a real Tally

1. Open your company in TallyPrime (port 9000 enabled: F1 > Settings > Connectivity).
2. `python verify_real_tally.py --company "Exact Company Name"`   (add `--from 20250401 --to 20260331` for a year that has data)
3. Send back the `responses/` folder (it contains your accounting data: strip or anonymise names first if you prefer).

The script only sends Export requests, so nothing in Tally changes.
