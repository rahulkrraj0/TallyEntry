from __future__ import annotations

from tallyentry_bank_engine import legacy_engine, service


def test_process_statement_uses_detected_pdf_issuer_over_mismatched_selection(
    tmp_path, monkeypatch
) -> None:
    path = tmp_path / "statement.pdf"
    path.write_bytes(b"%PDF-1.4")
    received_configs = []
    monkeypatch.setattr(legacy_engine, "detect_bank_from_pdf", lambda *_args, **_kwargs: "PNB")
    monkeypatch.setattr(legacy_engine, "extract_bank_account_number", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        legacy_engine,
        "extract_transactions",
        lambda _path, config, **_kwargs: (
            received_configs.append(config)
            or (
                [{
                    "Date": "01-04-2026",
                    "Narration": "UPI transfer",
                    "Withdrawal": 125.0,
                    "Deposit": 0.0,
                    "Closing_Balance": 875.0,
                }],
                1000.0,
            )
        ),
    )

    result = service.process_statement(path, bank_key="SBI")

    assert result.detected_bank == "PNB"
    assert result.bank_label == "Punjab National Bank"
    assert received_configs == [legacy_engine.BANK_CONFIGS["PNB"]]
    assert result.transactions[0].debit == "125.00"
    assert result.warnings[0] == (
        "The selected bank (State Bank of India) did not match the PDF issuer "
        "(Punjab National Bank); the statement was processed as Punjab National Bank."
    )


def test_process_statement_uses_selected_bank_when_pdf_issuer_is_unknown(
    tmp_path, monkeypatch
) -> None:
    path = tmp_path / "statement.pdf"
    path.write_bytes(b"%PDF-1.4")
    received_configs = []
    monkeypatch.setattr(legacy_engine, "detect_bank_from_pdf", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(legacy_engine, "extract_bank_account_number", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        legacy_engine,
        "extract_transactions",
        lambda _path, config, **_kwargs: (received_configs.append(config) or ([], 0.0)),
    )

    result = service.process_statement(path, bank_key="SBI")

    assert result.detected_bank == "SBI"
    assert received_configs == [legacy_engine.BANK_CONFIGS["SBI"]]
    assert result.warnings == [
        "No transactions were extracted. Check the statement format or bank selection."
    ]
