"""Read-only validation of the two unsigned native iOS compile outputs.
No signing, relaying, publishing, Xcode or network invocation here.
"""
from pathlib import Path
import plistlib
import stat
import sys

IDENTITIES={"CourtMobile":"ru.danchenko.courtmonitor",
            "CourtMobileCommercial":"ru.danchenko.courtmonitor.personal"}
MAX_PLIST=1024*1024

class BundleRefused(ValueError):
    pass

def require(condition):
    if not condition:
        raise BundleRefused("unexpected unsigned iOS bundle")

def ordinary(path, kind):
    m=path.lstat()
    return (kind(m.st_mode) and not stat.S_ISLNK(m.st_mode)
            and not (getattr(m,"st_file_attributes",0)&0x400))

def absent(path):
    try:path.lstat()
    except FileNotFoundError:return True
    return False

def check(scheme, app):
    require(scheme in IDENTITIES)
    app=Path(app)
    require(app.name==scheme+".app" and ordinary(app,stat.S_ISDIR))
    info=app/"Info.plist";exe=app/scheme
    require(ordinary(info,stat.S_ISREG) and ordinary(exe,stat.S_ISREG))
    require(0<info.stat().st_size<=MAX_PLIST and exe.stat().st_size>0)
    with info.open("rb") as f:
        raw=f.read(MAX_PLIST+1)
    require(len(raw)<=MAX_PLIST)
    data=plistlib.loads(raw)
    require(type(data) is dict and data.get("CFBundleIdentifier")==IDENTITIES[scheme]
            and data.get("CFBundleExecutable")==scheme and data.get("CFBundlePackageType")=="APPL"
            and data.get("CFBundleSupportedPlatforms")==["iPhoneOS"]
            and data.get("MinimumOSVersion")=="16.0")
    require(absent(app/"embedded.mobileprovision") and absent(app/"_CodeSignature"))
    if scheme=="CourtMobileCommercial":
        require(data.get("CourtPersonalOrigin","")==""
                and type(data.get("NSAppTransportSecurity")) is dict
                and data["NSAppTransportSecurity"].get("NSAllowsArbitraryLoads") is False)
    return True


def main(argv):
    if len(argv)!=3:
        return 2
    try:check(argv[1],argv[2])
    except (OSError,ValueError,TypeError,plistlib.InvalidFileException):
        print("unsigned iOS bundle validation failed",file=sys.stderr)
        return 2
    print("unsigned iOS bundle validation passed")
    return 0


if __name__=="__main__":
    raise SystemExit(main(sys.argv))
