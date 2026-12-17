{
  config,
  pkgs,
  ...
}: let
  # Stable whole-disk path for the WD Blue HDD (currently /dev/sda).
  # If this disk is ever replaced, regenerate with:
  #   readlink -f /dev/disk/by-id/* | grep sda  (or ls -l /dev/disk/by-id/)
  device = "/dev/disk/by-id/ata-WDC_WD10EZEX-08WN4A0_WD-WCC6Y2SSVPCH";
  # systemd-escape --path --suffix=device "$device"
  deviceUnit = "dev-disk-by\\x2did-ata\\x2dWDC_WD10EZEX\\x2d08WN4A0_WD\\x2dWCC6Y2SSVPCH.device";
  volumeUuid = "f749b534-63b0-4ca5-860b-ea67d15fa484";
  mountPoint = "/home/mirin/.HHD";
  # Keyfile is a sops-nix binary secret decrypted to /run/secrets before this service starts.
  keyfile = config.sops.secrets.veracrypt-hhd-keyfile.path;
  veracrypt = "${pkgs.d209.veracrypt}/bin/veracrypt";
in {
  # Create the mountpoint (owned by mirin) so the mounted volume stays accessible.
  systemd.tmpfiles.rules = [
    "d ${mountPoint} 0755 mirin users - -"
  ];

  systemd.services.veracrypt-hhd = {
    description = "Mount VeraCrypt-protected HHD at ${mountPoint}";
    # Wait for the sops keyfile to be decrypted and for the disk node to exist.
    after = ["local-fs.target" "sops-install-secrets.service" deviceUnit];
    # Restarting secret provisioning must not tear down an unlocked disk.
    wants = ["sops-install-secrets.service"];
    requires = [deviceUnit];
    wantedBy = ["multi-user.target"];
    restartIfChanged = false;
    stopIfChanged = false;
    unitConfig.X-StopOnReconfiguration = false;

    # VeraCrypt shells out to dmsetup/mount/fusermount/modprobe at runtime;
    # the default unit PATH only has coreutils/findutils/grep/sed/systemd.
    path = [pkgs.lvm2 pkgs.util-linux pkgs.kmod pkgs.fuse3 pkgs.fuse];

    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      RuntimeDirectory = "veracrypt-hhd";
      # Bound the stop timeout so a stuck VeraCrypt core-service cannot hang
      # shutdown.  (Best-effort dismount already ran in ExecStop.)
      TimeoutStopSec = "30s";
      # Mount in text/non-interactive mode. The volume has no password, only
      # the keyfile, so --password= supplies the empty password explicitly.
      ExecStart = pkgs.writeShellScript "veracrypt-hhd-mount" ''
        set -eu
        if mountpoint -q ${mountPoint}; then
          exit 0
        fi
        install -d -o mirin -g users -m 0755 ${mountPoint}
        # Other namespaces can keep the unlocked filesystem alive after dismount.
        mapper=/dev/mapper/veracrypt1
        if [[ -b "$mapper" ]]; then
          dm=$(readlink -e "$mapper")
          parents=(/sys/class/block/"$(basename "$dm")"/slaves/*)
          if [[ ''${#parents[@]} != 1 || ! /dev/$(basename "''${parents[0]}") -ef ${device} ]] ||
             [[ $(blkid -p -s UUID -o value "$mapper") != ${volumeUuid} ]]; then
            echo "Refusing to reuse $mapper: unexpected disk or filesystem" >&2
            exit 1
          fi
          touch /run/veracrypt-hhd/reused
          exec mount -t btrfs "$mapper" ${mountPoint}
        fi
        exec ${veracrypt} --text --non-interactive --mount --keyfiles=${keyfile} --password= ${device} ${mountPoint}
      '';
      # A reused mapping may no longer have a VeraCrypt process to handle dismount.
      ExecStop = pkgs.writeShellScript "veracrypt-hhd-stop" ''
        set -eu
        if [[ -e /run/veracrypt-hhd/reused ]]; then
          if findmnt -rn -M ${mountPoint} -S /dev/mapper/veracrypt1 -t btrfs >/dev/null; then
            umount ${mountPoint}
          fi
        else
          exec ${veracrypt} --text --non-interactive --dismount ${mountPoint}
        fi
      '';
      TimeoutStartSec = "2min";
    };
  };
}
