ALTER TABLE tally_companies
    ADD COLUMN IF NOT EXISTS display_name VARCHAR(255);
