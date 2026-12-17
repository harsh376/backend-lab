from apps.concepts.stacks.indent_outline import (
    AccountsService,
    LogsService,
    MarkdownService,
)


def test_markdown_service():
    service = MarkdownService()

    text = (
        "Firm handbook draft.\n"
        "# Tax Guide\n"
        "Read this first.\n"
        "## Deductions\n"
        "Home office rules apply.\n"
        "### Mileage\n"
        "Rate is 58 cents per mile.\n"
        "Keep a mileage log.\n"
        "## Credits\n"
        "Child tax credit.\n"
        "# Audit Checklist\n"
        "Confirm mileage log exists."
    )
    rows = service.build_index(text)
    assert rows == [
        "(root) | Firm handbook draft.\n",
        "Tax Guide | Read this first.\n",
        "Tax Guide > Deductions | Home office rules apply.\n",
        "Tax Guide > Deductions > Mileage | Rate is 58 cents per mile.\n"
        "Keep a mileage log.\n",
        "Tax Guide > Credits | Child tax credit.\n",
        "Audit Checklist | Confirm mileage log exists.\n",
    ]

    assert service.search(rows, "mileage") == [
        "Tax Guide > Deductions > Mileage | Rate is 58 cents per mile.\n"
        "Keep a mileage log.\n",
        "Audit Checklist | Confirm mileage log exists.\n",
    ]


def test_accounts_service():
    text = (
        "Assets\n"
        " Current\n"
        "  Cash: 1200\n"
        "  Receivables: 300\n"
        " Fixed\n"
        "  Equipment: 5000\n"
        " Intangible\n"
        "Liabilities\n"
        " Current\n"
        "  Payables: 450\n"
        "  Accrued Wages: 150\n"
        "Equity\n"
        " Retained Earnings: -200\n"
    )

    service = AccountsService()
    assert service.totals(text) == {
        "Assets": 6500,
        "Assets > Current": 1500,
        "Assets > Fixed": 5000,
        "Assets > Intangible": 0,
        "Equity": -200,
        "Liabilities": 600,
        "Liabilities > Current": 600,
    }


def test_logs_service():

    service = LogsService()

    text = (
        "BEGIN nightly\n"
        "INFO start\n"
        "BEGIN import\n"
        "ERROR row 87 bad date\n"
        "END import\n"
        "BEGIN reconcile\n"
        "BEGIN bank\n"
        "INFO matched 40\n"
        "END bank\n"
        "BEGIN ledger\n"
        "ERROR missing account 4010\n"
        "ERROR missing account 4020\n"
        "END ledger\n"
        "ERROR reconcile summary failed\n"
        "END reconcile\n"
        "END nightly\n"
        "ERROR outside any job"
    )

    assert service.errors(text) == {
        "nightly": 4,
        "nightly > import": 1,
        "nightly > reconcile": 3,
        "nightly > reconcile > bank": 0,
        "nightly > reconcile > ledger": 2,
    }
