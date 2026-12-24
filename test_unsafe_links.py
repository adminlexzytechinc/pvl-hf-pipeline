"""nested_archive.remove_links(): a link inside a package never leaks a file of
the build machine. Needs a system that can make links (Linux, the runner)."""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nested_archive as na                            # noqa: E402

tmp = tempfile.mkdtemp()
fails = 0


def ok(cond, label):
    global fails
    fails += not cond
    print(("  ok   " if cond else "  FAIL ") + label)


secret, d = os.path.join(tmp, "secret"), os.path.join(tmp, "stage")
os.makedirs(os.path.join(d, "fw"))
os.mkdir(secret)
for p, t in ((secret + "/key.txt", "SECRET"), (d + "/fw/boot.img", "boot"), (tmp + "/stage-other", "SECRET")):
    with open(p, "w") as f:
        f.write(t)
try:
    os.symlink(secret + "/key.txt", d + "/fw/abs.img")
except (OSError, NotImplementedError):
    print("skipped: this system cannot make links")
    sys.exit(0)
os.symlink("../../secret/key.txt", d + "/fw/relative.img")
os.symlink("abs.img", d + "/fw/chain.img")
os.symlink("../../stage-other", d + "/fw/prefix.img")
os.symlink(secret, d + "/folder")
os.symlink("missing", d + "/fw/dangling.img")
os.symlink("boot.img", d + "/fw/boot_b.img")
if hasattr(os, "mkfifo"):
    os.mkfifo(d + "/fw/pipe")
na.remove_links(d, log=lambda m: None)
left = sorted(os.path.relpath(os.path.join(r, n), d).replace("\\", "/") for r, ds, fs in os.walk(d) for n in ds + fs)
ok(left == ["fw", "fw/boot.img", "fw/boot_b.img"], "only the firmware is left: %s" % left)
ok(not os.path.islink(d + "/fw/boot_b.img") and open(d + "/fw/boot_b.img").read() == "boot",
   "a link to a file of the package becomes that file")
ok(open(secret + "/key.txt").read() == "SECRET", "nothing outside is touched")
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hf_build_worker.py"), encoding="utf-8").read()
ok(src.index("nested_archive.remove_links(staging_dir)") < src.index("locked = find_password_locked(staging_dir)"),
   "the build does it before reading anything")
shutil.rmtree(tmp)
print("\n%d failed" % fails)
sys.exit(1 if fails else 0)
