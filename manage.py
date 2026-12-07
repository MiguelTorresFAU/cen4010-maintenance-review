"""Local administration. Staff accounts are created here, never through the web app.

Usage:
    python manage.py create-staff [--db maintenance.sqlite3]
"""
import argparse
import getpass
import sys
from pathlib import Path

from service import MaintenanceService

DEFAULT_DB = Path(__file__).resolve().parent / 'maintenance.sqlite3'


def create_staff(db_path, ask=input, ask_secret=getpass.getpass, out=print):
    username = ask('Staff username: ')
    display_name = ask('Display name: ')
    password = ask_secret('Password (10-128 characters, not shown): ')
    if password != ask_secret('Repeat password: '):
        out('Passwords did not match. No account was created.')
        return 1
    service = MaintenanceService(db_path)
    try:
        service.create_staff_account(username, display_name, password)
    except ValueError as error:
        out(f'No account was created: {error}')
        return 1
    finally:
        service.close()
    out(f'Staff account created for {username.strip().lower()}.')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='Maintenance prototype administration')
    commands = parser.add_subparsers(dest='command', required=True)
    staff = commands.add_parser('create-staff', help='Create a staff account interactively')
    staff.add_argument('--db', default=str(DEFAULT_DB), help='SQLite database path')
    args = parser.parse_args(argv)
    if args.command == 'create-staff':
        return create_staff(args.db)
    return 2


if __name__ == '__main__':
    sys.exit(main())
