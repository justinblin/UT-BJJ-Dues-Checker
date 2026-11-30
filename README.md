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