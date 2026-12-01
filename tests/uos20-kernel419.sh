#!/bin/bash
# Run the exact native DEB on a real Linux 4.19 kernel and glibc 2.28 userspace.
set -euo pipefail
artifacts=$(realpath "$1")
mkdir -p "$2"
workspace=$(realpath "$2")
cpu_model=${SAG_UOS20_VM_CPU:-qemu64}
case "$cpu_model" in qemu64|phenom) ;; *) echo "Unsupported acceptance CPU: $cpu_model" >&2; exit 2;; esac
mkdir -p "$workspace/kernel" "$workspace/root" "$workspace/initrd"
sudo apt-get update
sudo apt-get install -y --no-install-recommends qemu-system-x86 busybox-static cpio kmod e2fsprogs
# The old test image supplies glibc 2.28, Xvfb and an ordinary test user.
docker build --platform linux/amd64 -t sag-uos20-vm-root -f packaging/uos20-native/Dockerfile.test packaging/uos20-native
docker create --name sag-uos20-vm-root sag-uos20-vm-root >/dev/null
docker export sag-uos20-vm-root | sudo tar -x -C "$workspace/root"
docker run --rm -v "$workspace/kernel:/kernel" sag-uos20-vm-root sh -c '
  apt-get -o Acquire::Check-Valid-Until=false -o Acquire::Retries=5 update >/dev/null
  image=$(apt-cache depends linux-image-amd64 | sed -n "s/.*Depends: \(linux-image-4\.19[^ ]*\).*/\1/p" | head -1)
  test -n "$image"
  cd /kernel
  apt-get -o Acquire::Retries=5 download "$image"
  dpkg-deb -x linux-image-*.deb extracted
'
kernel_version=$(basename "$workspace"/kernel/extracted/lib/modules/*)
[[ "$kernel_version" == 4.19.* ]]
sudo mkdir -p "$workspace/root/artifacts" "$workspace/root/usr/local/bin" "$workspace/root/sbin"
sudo cp "$artifacts"/*.deb "$workspace/root/artifacts/"
sudo chroot "$workspace/root" /bin/sh -c 'set -e; dpkg -i /artifacts/*.deb; getconf GNU_LIBC_VERSION'
sudo cp /bin/busybox "$workspace/root/usr/local/bin/busybox"
sudo cp packaging/uos20-native/smoke-uos20-native.py packaging/uos20-native/capture-x11.py "$workspace/root/usr/local/bin/"
if [ -f packaging/uos20-native/offline-acceptance.py ]; then
  sudo cp packaging/uos20-native/offline-acceptance.py "$workspace/root/usr/local/bin/"
fi
if [ -n "${SAG_UOS20_NUMERICAL_KIT:-}" ]; then
  test -f "$SAG_UOS20_NUMERICAL_KIT/python/bin/python3.12"
  sudo cp -a "$SAG_UOS20_NUMERICAL_KIT" "$workspace/root/numerical-kit"
  sudo cp packaging/uos20-native/probe-offline-python.py "$workspace/root/usr/local/bin/"
fi
cat > "$workspace/vm-init" <<'INIT'
#!/bin/sh
exec >/dev/console 2>&1
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export LANG=C.UTF-8
/usr/local/bin/busybox ip link set lo up
printf 'Kernel acceptance: '; uname -r
printf 'Userspace acceptance: '; getconf GNU_LIBC_VERSION
printf 'CPU acceptance: '; sed -n 's/^model name[[:space:]]*: //p' /proc/cpuinfo | head -1
printf 'CPU flags: '; sed -n 's/^flags[[:space:]]*: //p' /proc/cpuinfo | head -1
# Exercise the target's missing/unavailable user-namespace capability.
if [ -w /proc/sys/kernel/unprivileged_userns_clone ]; then
  echo 0 > /proc/sys/kernel/unprivileged_userns_clone
fi
if [ -w /proc/sys/user/max_user_namespaces ]; then
  echo 0 > /proc/sys/user/max_user_namespaces
fi
echo 'VM acceptance: user namespaces unavailable; upstream Tauri GTK 4.1 default mode'
if runuser -u sagtest -- xvfb-run -a dbus-run-session -- python3 /usr/local/bin/smoke-uos20-native.py; then
  numerical_status=0
  if [ -d /numerical-kit ]; then
    private=/usr/lib/sag-wiki/runtime/usr/lib/x86_64-linux-gnu
    runuser -u sagtest -- env PYTHONPATH=/numerical-kit/site-packages \
      OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
      "$private/ld-linux-x86-64.so.2" --library-path "$private" \
      /numerical-kit/python/bin/python3.12 -u /usr/local/bin/probe-offline-python.py || numerical_status=$?
  fi
  if [ "$numerical_status" -eq 0 ]; then
    echo SAG_UOS_KERNEL419_ACCEPTANCE_PASS
  else
    echo SAG_UOS_NUMERICAL_ACCEPTANCE_FAIL
  fi
else
  echo SAG_UOS_KERNEL419_ACCEPTANCE_FAIL
fi
sync
/usr/local/bin/busybox poweroff -f
while :; do sleep 1; done
INIT
sudo install -m 755 "$workspace/vm-init" "$workspace/root/sbin/sag-uos-vm-init"
mkdir -p "$workspace/initrd"/{bin,sbin,proc,sys,dev,newroot,lib/modules}
cp /bin/busybox "$workspace/initrd/bin/"
ln -s busybox "$workspace/initrd/bin/sh"
ln -s ../bin/busybox "$workspace/initrd/sbin/modprobe"
sudo cp -a "$workspace/kernel/extracted/lib/modules/$kernel_version" "$workspace/initrd/lib/modules/"
sudo depmod -b "$workspace/initrd" "$kernel_version"
cat > "$workspace/initrd/init" <<'INITRD'
#!/bin/sh
/bin/busybox --install -s /bin
export PATH=/bin:/sbin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
modprobe virtio_pci
modprobe virtio_blk
modprobe virtio_rng
modprobe crc32c_generic
modprobe ext4
for attempt in 1 2 3 4 5 6 7 8 9 10; do
  mount -t ext4 /dev/vda /newroot && break
  sleep 1
done
mount --move /proc /newroot/proc
mount --move /sys /newroot/sys
mount --move /dev /newroot/dev
exec switch_root /newroot /sbin/sag-uos-vm-init
INITRD
chmod 755 "$workspace/initrd/init"
(cd "$workspace/initrd"; find . -print0 | sudo cpio --null -o --format=newc) | gzip -1 > "$workspace/initramfs.gz"
image_size=4G
if [ -n "${SAG_UOS20_NUMERICAL_KIT:-}" ]; then image_size=12G; fi
if [ "${SAG_UOS20_FULL_OFFLINE:-0}" = 1 ]; then image_size=32G; fi
truncate -s "$image_size" "$workspace/root.img"
sudo mkfs.ext4 -q -F -O ^metadata_csum_seed,^orphan_file -d "$workspace/root" "$workspace/root.img"
accelerator=tcg,thread=multi
if [ "$cpu_model" = qemu64 ] && [ -r /dev/kvm ] && [ -w /dev/kvm ]; then accelerator=kvm; fi
memory=4096
cpus=2
vm_timeout=900
if [ "${SAG_UOS20_FULL_OFFLINE:-0}" = 1 ]; then
  memory=$(awk '/MemTotal/ {print int($2/1024)-2048}' /proc/meminfo)
  if [ "$memory" -gt 12288 ]; then memory=12288; fi
  if [ "$memory" -lt 4096 ]; then memory=4096; fi
  cpus=4
  vm_timeout=1800
fi
set +e
timeout -k 10s "${vm_timeout}s" qemu-system-x86_64 -accel "$accelerator" -cpu "$cpu_model" -m "$memory" -smp "$cpus" \
  -kernel "$workspace/kernel/extracted/boot/vmlinuz-$kernel_version" -initrd "$workspace/initramfs.gz" \
  -drive "file=$workspace/root.img,format=raw,if=virtio" \
  -object rng-random,id=rng0,filename=/dev/urandom -device virtio-rng-pci,rng=rng0 \
  -append 'root=/dev/vda rw console=ttyS0 quiet panic=-1' -nographic -no-reboot -nic none \
  > "$artifacts/kernel419-serial.log" 2>&1
vm_status=$?
set -e
cat "$artifacts/kernel419-serial.log"
[ "$vm_status" -eq 0 ]
grep -q '^SAG_UOS_KERNEL419_ACCEPTANCE_PASS' "$artifacts/kernel419-serial.log"
sudo debugfs -R "dump /tmp/uos20-desktop-smoke.png $artifacts/uos20-kernel419-smoke.png" "$workspace/root.img"
test -s "$artifacts/uos20-kernel419-smoke.png"
if [ "${SAG_UOS20_FULL_OFFLINE:-0}" = 1 ]; then
  sudo debugfs -R "dump /tmp/uos20-offline-acceptance.txt $artifacts/uos20-offline-acceptance.txt" "$workspace/root.img"
  test -s "$artifacts/uos20-offline-acceptance.txt"
fi
