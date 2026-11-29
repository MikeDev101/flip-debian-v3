"""This phone's stock identity as served at boot: /run/android-props, where flip-model put the family's own stock
properties (tools/platform/multi-model/model-data.py reads them from each family's stock super). One answer for every
program that needs it (Messaging, CarrierConfig, the hotspot, Bluetooth). A later line overrides an earlier one, as
the property service loads them. Unknown phone or no file: DEFAULT (nothing is claimed)."""

PROPS = "/run/android-props"


def prop(name, default="", path=PROPS):
    value = default
    try:
        with open(path, encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if line.startswith(name + "="):
                    value = line[len(name) + 1:].rstrip("\n")
    except OSError:
        pass
    return value


def device(path=PROPS):
    """Build.DEVICE (ro.product.device: Gflip6_NA_OM, Gflip6_ATT, Gflip6_CAN, Gflip6_USCC, Gflip6_TF)."""
    return prop("ro.product.device", "", path)


def public_name(path=PROPS):
    """The name the stock phone gives itself (ro.product.publicname: TCL FLIP 2, TCL CLASSIC, TCL Flip, TCL FLIP Plus)."""
    return prop("ro.product.publicname", "TCL FLIP 2", path)


TRACE = "/run/flip-device/trace"           # proinfo's date code and CUREF, as flip-model read them (stock init's names)
LABEL = "/usr/share/flip/models/regulatory.tsv"


def label(path=PROPS, table=LABEL):
    """This model's fixed E-Label facts (docs/ui/regulatory.md): fcc_id, canada_ic, bt_declaration and serial (what
    stock shows as the serial number: serialno or imei), from the table's row for Build.DEVICE. {} for a phone no row
    names: nothing is claimed."""
    name = device(path)
    try:
        with open(table, encoding="utf-8", errors="replace") as rows:
            for row in rows:
                fields = row.rstrip("\n").split("\t")
                if name and fields[0] == name and len(fields) == 5:
                    return {key: "" if value == "-" else value
                            for key, value in zip(("fcc_id", "canada_ic", "bt_declaration", "serial"), fields[1:])}
    except OSError:
        pass
    return {}
