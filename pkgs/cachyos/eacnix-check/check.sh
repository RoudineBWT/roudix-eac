# Checks the running boot against EAC Linux v2's published requirements, for
# the CachyOS path (systemd-boot straight from the firmware, no shim).
# Same command line as the shim/grub variant's eacnix-check, which the module
# wraps; flags this script has no use for are accepted and ignored.
dir=eacnix
kernel_release=
ca=
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) dir=$2; shift 2 ;;
    --kernel-release) kernel_release=$2; shift 2 ;;
    --ca) ca=$2; shift 2 ;;
    *) shift ;;
  esac
done

fail=0
row() { # status requirement detail
  local sym
  case "$1" in
    pass) sym="✓" ;;
    warn) sym="!" ;;
    fail) sym="✗"; fail=1 ;;
    *) sym="?" ;;
  esac
  printf '%s %-8s%-46s  %s\n' "$sym" "$1" "$2" "$3"
}

efivar() { tail -c +5 "/sys/firmware/efi/efivars/$1" 2>/dev/null | tr -d '\0' || true; }
hex() { od -An -v -tx1 "$1" | tr -d ' \n'; }
LOADER_GUID=4a67b082-0a4c-41cf-b6c7-440b29bb8c4f
GLOBAL_GUID=8be4df61-93ca-11d2-aa0d-00e098032b8c
IMAGE_GUID=d719b2cb-3d3a-4596-a3bc-dad00e67656f

# The firmware must start CachyOS's systemd-boot itself, not through another boot manager.
loader=$(efivar "LoaderInfo-$LOADER_GUID")
image=$(efivar "LoaderImageIdentifier-$LOADER_GUID")
want="\\EFI\\$dir\\systemd-bootx64.efi"
if [ -z "$image" ]; then
  row fail "Boot path" "no systemd-boot loader variables (not booted via systemd-boot?)"
elif [ "${image,,}" = "${want,,}" ]; then
  row pass "Boot path" "firmware started CachyOS's systemd-boot ($loader)"
else
  row fail "Boot path" "booted via $image ($loader), not $want"
fi

if [ "$(od -An -t u1 -j4 -N1 "/sys/firmware/efi/efivars/SecureBoot-$GLOBAL_GUID" 2>/dev/null | tr -d ' ')" = 1 ]; then
  row pass "Secure Boot" "enabled"
else
  row fail "Secure Boot" "disabled"
fi

# The CA has to be in the firmware's db: that is what lets the firmware start systemd-boot.
if [ -z "$ca" ]; then
  row warn "CachyOS EAC CA in the firmware db" "no CA given to this check"
elif [ ! -r "/sys/firmware/efi/efivars/db-$IMAGE_GUID" ]; then
  row warn "CachyOS EAC CA in the firmware db" "db is not readable"
elif hex "/sys/firmware/efi/efivars/db-$IMAGE_GUID" | grep -qF "$(hex "$ca")"; then
  row pass "CachyOS EAC CA in the firmware db" "enrolled"
else
  row fail "CachyOS EAC CA in the firmware db" "missing: put the firmware in Setup Mode and run 'sbctl enroll-keys -m -f --custom'"
fi

if [ -e /sys/class/tpm/tpm0 ]; then
  if [ "$(cat /sys/class/tpm/tpm0/tpm_version_major 2>/dev/null)" = 2 ]; then
    row pass "TPM 2.0" "present"
  else
    row fail "TPM 2.0" "a TPM is present but it is not 2.0"
  fi
else
  row fail "TPM 2.0" "no TPM (enable fTPM / PSP in the firmware)"
fi

# securityfs files always report size 0 (and this one is root-only), so test existence.
if [ -e /sys/kernel/security/tpm0/binary_bios_measurements ]; then
  row pass "Measured boot" "event log present"
else
  row fail "Measured boot" "no TPM event log (run as root?)"
fi

running=$(uname -r)
if [ -n "$kernel_release" ]; then
  if [ "$running" = "$kernel_release" ]; then
    row pass "Signed kernel (well-known key)" "running CachyOS's $running"
  else
    row fail "Signed kernel (well-known key)" "running $running, not CachyOS's $kernel_release"
  fi
else
  case "$running" in
    *-cachyos-eac) row pass "Signed kernel (well-known key)" "running $running" ;;
    *) row fail "Signed kernel (well-known key)" "running $running, not CachyOS's" ;;
  esac
fi

if [ "$(cat /sys/module/module/parameters/sig_enforce 2>/dev/null)" = Y ]; then
  row pass "Module signature enforcement" "module.sig_enforce active"
else
  row fail "Module signature enforcement" "module.sig_enforce not active"
fi

tainted=$(cat /proc/sys/kernel/tainted)
if [ $((tainted & 8192)) -ne 0 ]; then
  row fail "No unsigned modules" "the kernel is tainted by an unsigned module"
else
  row pass "No unsigned modules" "none loaded"
fi

if grep -q '\[integrity\]' /sys/kernel/security/lockdown 2>/dev/null; then
  row pass "Kernel lockdown" "integrity"
else
  row fail "Kernel lockdown" "$(cat /sys/kernel/security/lockdown 2>/dev/null || echo unavailable)"
fi

if [ "$(cat /proc/sys/kernel/kexec_load_disabled 2>/dev/null)" = 1 ]; then
  row pass "kexec disabled" "kernel.kexec_load_disabled=1"
else
  row fail "kexec disabled" "kexec is not disabled"
fi

if tr ',' '\n' </sys/kernel/security/lsm 2>/dev/null | grep -qx bpf; then
  row pass "BPF LSM" "active ($(cat /sys/kernel/security/lsm))"
else
  row fail "BPF LSM" "not active"
fi

if [ -n "$(ls -A /sys/kernel/iommu_groups 2>/dev/null)" ] && grep -qw 'iommu.passthrough=0' /proc/cmdline; then
  row pass "IOMMU" "groups present, iommu.passthrough=0"
else
  row fail "IOMMU" "no IOMMU groups (enable IOMMU in the firmware) or iommu.passthrough=0 missing from the command line"
fi

# Linux trusts every MOK for module signatures, and Epic wants each to be well-known.
# This path has no shim, so the strict rule is the safe one: none at all.
if mokutil --list-enrolled 2>/dev/null | grep -q 'Subject:'; then
  row fail "Only well-known MOKs" "MOKs are enrolled; remove them (mokutil --delete) or move the keys to the firmware db"
else
  row pass "Only well-known MOKs" "no MOKs enrolled"
fi

if systemctl is-enabled --quiet easyanticheat_eos.socket 2>/dev/null; then
  row pass "EAC service" "easyanticheat_eos.socket enabled"
else
  row warn "EAC service" "easyanticheat_eos.socket is not enabled (launch the game once, or run Epic's setup)"
fi

printf '\nThese are Epic'"'"'s published requirements; EAC itself may check more.\n'
exit "$fail"
