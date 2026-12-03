"""Setup: python manage.py create-user NAME ROLE | import ADMIN vitals.csv targets.csv"""
import getpass, sys
from vitanova import auth, importer
from vitanova.db import connect

con = connect("vitanova.db")
if len(sys.argv) == 4 and sys.argv[1] == "create-user":
    auth.create_user(con, sys.argv[2], getpass.getpass("Password (8+ characters): "), sys.argv[3])
    print("User created")
elif len(sys.argv) == 5 and sys.argv[1] == "import":
    user = auth.login(con, sys.argv[2], getpass.getpass())
    if not user:
        sys.exit("Login failed")
    print(importer.import_csv(con, user, sys.argv[3], sys.argv[4]))
else:
    sys.exit(__doc__)
