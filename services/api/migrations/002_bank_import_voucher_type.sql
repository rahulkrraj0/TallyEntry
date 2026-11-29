ALTER TABLE bank_import_transactions
    ADD COLUMN IF NOT EXISTS voucher_type VARCHAR(255);
