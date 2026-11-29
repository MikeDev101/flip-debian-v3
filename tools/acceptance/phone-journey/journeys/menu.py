"""The Menu on the phone (docs/ui/menu.md): pages of nine that wrap, the place digits, Move kept in the store,
Hide and Hidden apps, List and Grid view, Reset. Runs only on a stock Menu and leaves a stock Menu (its store
compared), whatever it changed in between."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j

STORE = "/etc/flip/menu"
LEFT_UNSET = "if this stopped with the Menu changed: Menu > Options > Reset"


def stored(phone):
    """The Menu's store on the phone, "" when it is absent or empty (the stock Menu)."""
    return phone.ssh(f"cat {STORE} 2>/dev/null; true").strip()


def line(phone, key):
    return next((l.split("=", 1)[1] for l in stored(phone).splitlines() if l.startswith(key + "=")), "")


def choose(phone, name, known):
    """Menu Options: KNOWN are the options expected, in order; down to NAME, and OK with the focus read on it."""
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", *known)
    if known.index(name):
        phone.keys(",".join([f"{j.DOWN}:300"] * known.index(name)))
    phone.expect_focus(name)
    phone.keys(f"{j.OK}:1500")


def run(phone):
    if stored(phone):
        raise j.JourneyError("the Menu is not stock on this phone; this journey only runs on a stock Menu")
    try:
        phone.keys(f"{j.OK}:1500")
        phone.expect("Menu", "Options", "Open", *j.MENU[:9], absent=j.MENU[9:])
        phone.expect_focus("Phone")
        phone.publish("page-1", "The Menu: nine apps a page, dots for the pages")

        # pages: Right past the last column, wrapping; Left before the first
        phone.keys(f"{j.RIGHT}:300,{j.RIGHT}:500")
        phone.expect_focus("Contacts")
        phone.keys(f"{j.RIGHT}:900")
        phone.expect("Menu", *j.MENU[9:], absent=j.MENU[:9])
        phone.expect_focus("Music")
        phone.publish("page-2", "Right from the last column: the second page")
        phone.keys(f"{j.digit('2')}:500")                              # a digit is a place of the page in view
        phone.expect_focus("Calculator")
        phone.keys(f"{j.digit('7')}:500")                              # no seventh place here
        phone.expect_focus("Calculator")
        phone.keys(f"{j.RIGHT}:400,{j.RIGHT}:900")                     # Note, then past the last app: the first page
        phone.expect("Menu", *j.MENU[:9])
        phone.expect_focus("Phone")
        phone.keys(f"{j.LEFT}:900")                                    # and back before the first: the last page
        phone.expect_focus("Note")
        phone.steps.append("the pages wrap both ways")

        # an app opens from page 2 and its page is still in view afterwards
        phone.keys(f"{j.digit('2')}:500")
        phone.expect_focus("Calculator")
        phone.keys(f"{j.OK}:1800")
        phone.expect("Calculator", "Clear All")
        phone.keys(f"{j.RIGHT_SOFT}:1500")
        phone.expect("Menu", *j.MENU[9:])
        phone.expect_focus("Calculator")

        # Move: Calculator carried one place left, kept in the store, shown again after leaving the Menu
        choose(phone, "Move", ("Move", "Hide", "List view"))
        phone.expect("Move", "Place", "Cancel")
        phone.publish("move", "Options > Move: the arrows carry the app, Place keeps it")
        phone.keys(f"{j.LEFT}:700,{j.OK}:500")
        phone.expect("Moved", "Menu", timeout=5)
        order = line(phone, "order").split(",")
        moved = ["Calculator", "Music", *j.MENU[11:]]                 # page 2 with Calculator one place left
        if order[9:] != moved or sorted(order) != sorted(j.MENU):
            raise j.JourneyError("the store does not hold the moved order")
        phone.steps.append("the store holds the new order")
        phone.home()
        phone.keys(f"{j.OK}:1500,{j.LEFT}:900")
        phone.expect_focus("Note")
        phone.keys(f"{j.digit('1')}:500")
        phone.expect_focus("Calculator")

        # Move, then Back: nothing changes
        choose(phone, "Move", ("Move", "Hide", "List view", "Reset"))
        phone.keys(f"{j.RIGHT}:600,{j.BACK}:900")
        phone.expect("Menu", "Options")
        if line(phone, "order").split(",")[9:] != ["Calculator", "Music", *j.MENU[11:]]:
            raise j.JourneyError("a cancelled move changed the store")
        phone.steps.append("a cancelled move changed nothing")

        # Hide and show again
        phone.expect_focus("Calculator")
        choose(phone, "Hide", ("Move", "Hide", "List view", "Reset"))
        phone.expect("Hidden", "Menu", timeout=5, absent=("Calculator",))
        if line(phone, "hidden") != "Calculator":
            raise j.JourneyError("the store does not hold the hidden app")
        phone.publish("hidden", "Options > Hide: the app leaves the Menu")
        choose(phone, "Hidden apps", ("Move", "Hide", "Hidden apps", "List view", "Reset"))
        phone.expect("Hidden apps", "Calculator", "Show", "Back")
        phone.publish("hidden-apps", "Options > Hidden apps")
        phone.expect_focus("Calculator")
        phone.keys(f"{j.OK}:1500")
        phone.expect("Menu", "Options")
        if line(phone, "hidden") or line(phone, "order").split(",")[-1] != "Calculator":
            raise j.JourneyError("Show did not bring the app back at the end")
        phone.steps.append("hidden, listed, shown again at the end")

        # Settings offers no Hide
        phone.home()
        phone.keys(f"{j.OK}:1500,{j.digit('6')}:500")
        phone.expect_focus("Settings")
        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options", "Move", "List view", absent=("Hide",))
        phone.keys(f"{j.BACK}:900")

        # List view and back
        choose(phone, "List view", ("Move", "List view", "Reset"))
        phone.expect("Menu", "Settings", "Files", "Options", "Open")
        phone.expect_focus("Settings")                                 # the same app, in view, in the other layout
        if line(phone, "layout") != "list":
            raise j.JourneyError("the store does not say list")
        phone.publish("list", "Options > List view (stock's other layout)")
        choose(phone, "Grid view", ("Move", "Grid view", "Reset"))
        if line(phone, "layout") != "grid":
            raise j.JourneyError("the store does not say grid")
        phone.expect("Menu", *j.MENU[:9])
        phone.expect_focus("Settings")
        phone.steps.append("list and grid, each in the store")

        # Reset: Cancel first, then for real
        choose(phone, "Reset", ("Move", "List view", "Reset"))
        phone.expect("Reset the Menu?", "Cancel")
        phone.publish("reset", "Options > Reset asks")
        phone.keys(f"{j.RIGHT_SOFT}:1200")
        if not stored(phone):
            raise j.JourneyError("Cancel reset the Menu")
        choose(phone, "Reset", ("Move", "List view", "Reset"))
        phone.expect("Reset the Menu?", "Cancel")
        phone.keys(f"{j.LEFT_SOFT}:1500")
        phone.expect("Menu", *j.MENU[:9], absent=j.MENU[9:])
        if stored(phone):
            raise j.JourneyError("after Reset the store is not empty")
        phone.steps.append("Reset: the stock Menu, the store empty")
    except j.JourneyError as problem:
        raise j.JourneyError(f"{problem} ({LEFT_UNSET})") from None
