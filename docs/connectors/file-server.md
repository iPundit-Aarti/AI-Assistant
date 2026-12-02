# File server connector

The connector reads a folder that the operating system has already mounted. It
does not mount shares or implement SMB/NFS itself. The service account running
Lumen must be able to read `root_path`.

Configure `root_path`, optional `include_patterns` and `exclude_patterns`, and
`max_file_mb` on the source. An empty include list accepts all supported file
types. Paths are stored relative to the mounted folder; renaming a file is
therefore a deletion of its old path and an addition at its new path.

## Linux

Install the mount tools through your normal system-administration process:
`cifs-utils` for a Windows share, or the NFS client tools for an NFS export.
Create the mount point and a credentials file outside the repository. For
example, `/etc/samba/lumen-files`:

```ini
username=SERVICE_ACCOUNT
password=REPLACE_WITH_SECRET
domain=EXAMPLE
```

Restrict the credentials file to root (`chmod 600`). Add the appropriate entry
to `/etc/fstab`, substituting the server/share and mount point:

```text
//fileserver/share /mnt/lumen-files cifs credentials=/etc/samba/lumen-files,ro,_netdev 0 0
```

For NFS, use the export path instead, for example:

```text
fileserver:/export/share /mnt/lumen-files nfs ro,_netdev 0 0
```

Mount the share and verify that the Lumen service account can list and read
files under the mount point before using it as `root_path`. Do not put
credentials in the source settings or in this repository.

## Windows

Use the share's UNC path as `root_path`, for example
`\\fileserver\share`. A mapped drive is also supported, but it must be mapped
for the same Windows account and service context that runs Lumen; interactive
drive mappings are often not visible to Windows services.

Use **Test connection** after mounting/configuring the path. It checks that the
configured root is a readable directory.
