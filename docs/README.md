## Setup Instructions
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
Copy `docs/.env.example` to `.env` in the project root and fill in the bot token, server ID, and role IDs. The bot needs Manage Roles, a role above Member/Prospective Member, and the Server Members Intent.

Optional, only for `--llm-fallback`: set `GEMINI_API_KEY` and `GEMINI_MODEL` (a model code from Google's Gemini API models page) in `.env`.


## Running Instructions
Put the CSV in the root folder, then
```powershell
python dues_parser.py "UT RecSports.csv" --amount 95 --dry-run   # preview
python dues_parser.py "UT RecSports.csv" --amount 95             # for real
```
Flags:
`--amount` (required; expected dues like `95`, or `skip`)
`--dry-run` (preview only)
`--llm-fallback` (Gemini retries usernames not found; needs `GEMINI_API_KEY` and `GEMINI_MODEL`)
`--state` / `--success-file` / `--failure-file` (custom file paths).

Output goes in `runs/`: `success.csv` (appended), `failure.csv` (overwritten, fix by hand). `state.json` tracks the last row processed; delete it to reprocess everything.


## Situation
Want to parse dues for club, then add user to the "Member" role on Discord and remove the "Prospective Member" role.

Who's using it?
    Club officers pulling the csv from the Recsports Internal Portal, then running this program
How many requests?
    Likely once a week ish, if there's a way to completely automate it, maybe once a day
What exactly is the program doing?
    Store a file w/ the row id of the last member checked
    Read the csv file for all rows after the last member added
        Parse out the "Type" section & check it's "Credit (Income)"
        Parse out the "Amount" section & check it's $80.00 or $95.00
            Flag for what amount to check for or skip check
        Parse out the "Notes" section & get the Discord username
            Send to LLM if normal parsing fails
    Use the Discord API to add/remove the roles from the user
    Record the rows that failed in a file (replace)
        Manually add after run
    Record the rows that succeeded in a file (append)
What exactly do inputs/outputs look like?
    Input example: UT RecSports csv file
        In the Notes column, the section between the -'s will be the discord username instead of the current info
    Output example:
        Failure file: <eid of user>, <name of user>, <date of transaction>, <row id>, <reason for failure>
        Success file: <eid of user>, <name of user>, <date of transaction>, <row id>