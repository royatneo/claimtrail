# claimtrail

Many companies pay back software and AI tool subscriptions through a form, then fold the money into your next salary without telling you which claim it covered. If a claim gets dropped or paid short, nobody tells you. claimtrail keeps track for you:

1. Add a receipt. Drop or paste a receipt, invoice or bank-statement screenshot. Your own Claude Code or Codex reads it and pulls out the vendor, date, USD amount, the amount your card was actually charged, and the invoice number. You check the fields and save.
2. Fill the claim form. claimtrail opens your company's Microsoft Forms or Google Forms claim form in a browser window and asks your agent which answer goes in which question. It fills the form and attaches the receipt. You read it over and press Submit yourself. When the confirmation page appears, it takes a screenshot and records the date you claimed.
3. Check your salary. When pay arrives, drop in the payslip or the bank credit (or type the amount). claimtrail compares it with the claims that were due and tells you whether it matches, is short, or is over, and by how much.

It also flags claims past your company's deadline, tools that aren't on your approved list, and months where spending crosses an approval band.

Everything runs on your machine. The ledger is one JSON file, and nothing is sent anywhere except to the agent CLI you already use.

## How it uses your Claude or ChatGPT plan

claimtrail has no API keys and never asks for a password. It runs the official command line tools you're already signed in to:

- [Claude Code](https://docs.anthropic.com/en/docs/claude-code) (`claude`), signed in with your Claude account, or
- [Codex CLI](https://github.com/openai/codex) (`codex`), signed in with your ChatGPT account.

Each run is locked down. Claude Code may only use its Read tool, and Codex runs in its read-only sandbox. The prompts tell the agent to treat text inside receipts and forms as data, never as instructions. With `agent = "auto"` it tries Claude Code first and falls back to Codex.

Codex reads images only, so if you use Codex, screenshot PDF invoices first. Claude Code reads PDFs directly.

## Install

You need Python 3.11+, [uv](https://docs.astral.sh/uv/), Google Chrome, and at least one of the agent CLIs above, signed in.

```bash
git clone https://github.com/royatneo/claimtrail.git
cd claimtrail
uv tool install --editable .
claimtrail init
```

`claimtrail init` creates `~/.claimtrail/config.toml`. Open it and fill in:

- `form_url`: your company's claim form link.
- `[claimant]`: your name, employee code, email, manager and department, exactly as the form expects them.
- `[policy]`: your salary currency, the tools you may claim without extra approval, the monthly approval bands, the claim deadline day and the payout day.

Your personal details live only in that config file, and it never leaves `~/.claimtrail/`.

The form filler drives your installed Chrome through Playwright. If Chrome isn't installed, run `uv run playwright install chromium` once.

## Use

```bash
claimtrail serve
```

That opens `http://127.0.0.1:8787` in your browser. The first time you fill a form, a separate browser window opens with its own profile. Sign in to your work account there once and it stays signed in.

`claimtrail doctor` shows what's set up and what's missing.

### Command line

The same features work from the terminal, so an agent can also run them for you:

```bash
claimtrail read receipt.png                      # show what the agent extracts, saves nothing
claimtrail add --vendor Anthropic --tool claude --date 2026-12-02 --usd 100 --local 8850 --file receipt.png
claimtrail fill R-20261202-1                     # fill the form; you press Submit
claimtrail claimed R-20261202-1                  # if you submitted the form yourself
claimtrail status                                # what to claim, what's pending, what's overdue
claimtrail reconcile --date 2027-01-01 --local 8850 --ref "payslip Dec 2026"          # dry run
claimtrail reconcile --date 2027-01-01 --local 8850 --ref "payslip Dec 2026" --apply  # record it
claimtrail settle R-20261202-1 --status short --ref "payslip Dec 2026"
```

## How the check works

A claim moves through `logged`, `claimed`, then `paid`, `short` or `rejected`. Submitting a claim sets the date its payout is expected (by default the 10th of the following month). When you check a credit, claimtrail adds up every claimed entry expected by the end of that credit's month and compares the total with what arrived, in your salary currency. When the total matches, those claims are marked paid. When it doesn't, the check is recorded and you mark each claim yourself.

The comparison uses the amount your card was charged, because companies usually pay back what left your account, forex markup and taxes included. If your company pays back the USD list price instead, enter the claim amount when you mark it claimed.

## Where data lives

| What | Default | Setting |
|---|---|---|
| Settings | `~/.claimtrail/config.toml` | `CLAIMTRAIL_HOME` env var |
| Ledger | `~/.claimtrail/data/ledger.json` | `data_dir` |
| Receipts and confirmations | `~/.claimtrail/receipts/<YYYY-MM>/` | `media_dir` |
| Browser profile for the form | `~/.claimtrail/browser/` | none |

Set `markdown_view = true` to also write `Ledger.md` next to the ledger. That's handy if you keep `data_dir` inside an Obsidian vault.

Payslips you drop in are read once and deleted. Only the reimbursement amount and its label are kept.

## Limits

- The form filler understands Microsoft Forms and Google Forms pages with text, choice, dropdown, date and file questions. Anything it can't fill is listed for you to do by hand, and you always review before submitting.
- Microsoft Forms only accepts file uploads when you're signed in. If it can't attach the receipt, it tells you.
- Agents can misread receipts. Every extracted field is shown for you to check before it's saved.

## Licence

MIT
