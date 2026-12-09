import sys
from pathlib import Path

COVERAGE_EXEC = (
    "ExecStart=python3 -m coverage run "
    "--source=/usr/lib/python3/dist-packages/cloudinit --append /usr"
)

service_dir = (
    Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/lib/systemd/system/")
)

# Since the single process optimization, the process that runs cloud-init is
# started by cloud-init-main.service and the stage services are shell shims
# that talk to it over unix sockets. Releases (and distributions carrying the
# no-single-process patch) may instead start cloud-init directly from each
# stage service. Wrap every unit that starts cloud-init from /usr rather than
# assuming a particular layout.
wrapped = []
for file_path in sorted(service_dir.glob("cloud*.service")):
    content = file_path.read_text()
    new_content = content.replace("ExecStart=/usr", COVERAGE_EXEC)
    if new_content != content:
        file_path.write_text(new_content)
        wrapped.append(file_path.name)

if not wrapped:
    print(
        "Error: no cloud-init service in "
        + str(service_dir)
        + " has an ExecStart=/usr line to wrap"
    )
    sys.exit(1)

print("Enabled coverage for: " + ", ".join(wrapped))
