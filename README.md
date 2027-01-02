# VElastic

VElastic is a tool that sends the results of
[Velociraptor](https://docs.velociraptor.app/) hunts to
Elasticsearch. It should work with any Elasticsearch 8 or 9 and is tested with
[Security Onion](https://securityonionsolutions.com/) 2.4.

You run a hunt in Velociraptor across your endpoints; VElastic takes the
results (process lists, event logs, Prefetch, USN journal, SRUM, ...),
converts them to the Elastic Common Schema (ECS) and indexes them into
Elasticsearch. There you can search them alongside your other
logs and run Kibana detection rules (KQL, EQL, ES|QL) over them; a set of
ready-made rules is in [`detection-rules/`](detection-rules/).

It comes as a command-line tool and a desktop GUI. A twin, **vopen**, sends the
same results to OpenSearch, tested with the
[Wazuh](https://wazuh.com/) 5.0 indexer; see
[vopen](velo_to_so_full/USAGE.md#vopen-opensearch-and-wazuh).

Results land in `logs-velociraptor.<artifact>-default` data streams, so
anything that matches `logs-*` sees them.

![Operational cycle](docs/operational-cycle.png)

## What's here

| Path | What it is |
|---|---|
| [`velo_to_so_full/`](velo_to_so_full/) | **VElastic**: the exporter. CLI (`velastic_cli.py`) and PyQt6 GUI (`velastic_gui.py`) over a shared core; `vopen_cli.py` and `vopen_gui.py` are the same for OpenSearch and Wazuh. |
| [`velo_to_so_full/mappings/elasticsearch/`](velo_to_so_full/mappings/elasticsearch/) | One YAML allowlist per artifact: which fields to export, their ECS names and Elasticsearch types. vopen has its own copies in [`mappings/opensearch/`](velo_to_so_full/mappings/opensearch/). |
| [`tools/query_velo.py`](tools/query_velo.py) | Small CLI to run any VQL query over the gRPC API and print the rows as JSON lines (also used to launch hunts). |
| [`tools/create_vopen_user.py`](tools/create_vopen_user.py) | Creates the limited Wazuh user `vopen` exports with (see [INSTALL.md](INSTALL.md) §3.3). |
| [`detection-rules/`](detection-rules/) | Elastic detection rules (EQL, KQL, ES\|QL) over the exported data, one folder per rule: `confirmed/` (run in Kibana, with the Kibana export) and `proposed/` (not yet tested). |
| [`custom-velo-hunts/`](custom-velo-hunts/) | Custom Velociraptor artifacts the rules need (e.g. IIS logs). |
| [`docs/`](docs/) | Architecture diagrams, the presentations and the video guide. |

## Features

- **Hunt-based export:** one-shot (`--hunt H.xxxx`) or continuous (`--watch`):
  it polls for stopped hunts whose description starts with `export_`.
- **Mapping-driven normalization:** only fields listed in a mapping are
  indexed, renamed to ECS (Evtx follows Winlogbeat's `winlog.*` layout so
  stock rules match) and typed through an index template. Multi-source
  artifacts (e.g. SRUM) map per source.
- **Streaming:** rows go from gRPC to the Elasticsearch bulk API without being
  held in memory, so million-row hunts are fine.
- **Idempotent:** deterministic document IDs (a hash of the row; identical
  rows are numbered, so none is lost), so re-exporting a hunt does not create
  duplicates.
- **Verified:** every export is checked by counting the documents in
  Elasticsearch; failures are retried and recorded in `velastic-state.json`.
- **Hunt presets:** save a set of artifacts under a name, such as
  "Persistence", and launch it as one hunt whenever you want, on all machines or
  on some, with a CPU limit ([how](velo_to_so_full/USAGE.md#hunt-presets)).

  ![Launching a hunt preset in the VElastic GUI: its artifacts, the target and the query that will run](docs/velastic-presets.png)
- **Scheduled hunts:** launch hunts periodically with cron times and moving date
  parameters while watch mode is on ([how](velo_to_so_full/USAGE.md#scheduled-hunts)).

  ![Editing a schedule in the VElastic GUI](docs/velastic-scheduler.png)
- **Self-generated network map:** see which endpoints are in which subnet, and find devices that
  have no Velociraptor agent: forgotten machines, printers, or something that
  shouldn't be there. Arrange it by dragging, add routers, switches, notes and
  lines by hand, or see it as a table; export it as SVG, PNG or CSV. Opening it
  launches a small hunt for the clients' ARP caches
  ([how](velo_to_so_full/USAGE.md#self-generated-network-map)).

  ![The self-generated network map in the VElastic GUI, with invented names: what is drawn by hand is dashed](docs/velastic-network-map.png)
- **Accounts (experimental):** see which accounts were used on which Windows computers in the
  last 7 days (at the keyboard, by remote desktop, or with other credentials),
  and what is new compared with a baseline you approved: a new account, or an
  account's first remote desktop logon
  ([how](velo_to_so_full/USAGE.md#accounts)).

  ![The Accounts window in the VElastic GUI, with invented names: three changes are marked as new](docs/velastic-accounts.png)
- **Detection rules sync:** compare the rules in Kibana with
  [`detection-rules/`](detection-rules/), see what differs, and copy one or
  several either way. New rules arrive in Kibana switched off
  ([how](velo_to_so_full/USAGE.md#detection-rules-copy-them-from-kibana)).

  ![The Detection rules window in the VElastic GUI: two rules are ticked to be sent to Kibana](docs/velastic-detection-rules.png)
- **GUI:** settings (applied at once), hunt launch, export with progress/ETA,
  watch mode, mapping editor with ECS suggestions, a prompt for results that
  have no mapping yet, server health indicators, and CPU/memory gauges.
- **Single instance:** a lock file keeps two VElastic processes (CLI or GUI)
  from exporting at the same time.

## Screenshot

The GUI in watch mode: processed hunts on the left, the activity log on the
right, and server health, the next scheduled hunt and the buttons for
presets, detection rules, accounts and the network map at the bottom.

![VElastic GUI](docs/velastic-gui.png)

## Presentation and video guide

- **Part 1, slides:** [VElastic_part1.pptx](docs/presentations/VElastic_part1.pptx)
  covers what VElastic does, how it works, and what mappings and detection
  rules add.
- **Part 2, video (66 min):** a hands-on demo: the CLI, launching and exporting
  hunts, and detection rules in Kibana.
  [Watch it on YouTube](https://youtu.be/JWca7gGBavY) or download the original,
  [guide_part2.mp4](docs/presentations/guide_part2.mp4) (211 MB).
- **Part 3, slides:** [VElastic_part3.pptx](docs/presentations/VElastic_part3.pptx)
  covers the additional modules: hunt presets, the scheduler, the self-generated
  network map, the accounts baseline and the detection rules sync.

[![Watch the VElastic video guide on YouTube](https://img.youtube.com/vi/JWca7gGBavY/maxresdefault.jpg)](https://youtu.be/JWca7gGBavY)

The MP4 is stored with [Git LFS](https://git-lfs.com/). Without `git-lfs`
installed, a clone gets a small pointer file in its place. To clone without
downloading the video, set `GIT_LFS_SKIP_SMUDGE=1`.

## Requirements

- Velociraptor server with the gRPC API enabled and an API user
  (`api` role to export; `investigator` too if you want to launch hunts).
- Elasticsearch 8 or 9 with Kibana, reachable on port 9200 (tested with
  Security Onion 2.4).
- For the EQL and ES|QL rules in `detection-rules/`: the Elastic Security app
  in Kibana (on Security Onion, its own Detections module takes Sigma, Suricata and
  YARA only).
- Python 3.10+ (tested on 3.12). On Linux the GUI also needs `libxcb-cursor0` (Qt ≥ 6.5).

Full setup (API user, certificates, Elasticsearch user and firewall) is in
[INSTALL.md](INSTALL.md).

## Quick start

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r velo_to_so_full/requirements.txt

# API client config, generated on the Velociraptor server (holds a private key: keep it secret)
#   velociraptor --config server.config.yaml config api_client --name=<api-user> --role=api api_client.yaml

# Test the connection
python3 tools/query_velo.py --config api_client.yaml --vql "SELECT * FROM info()"

# Launch a hunt (prints its ID)
python3 tools/query_velo.py --vql "SELECT hunt(description='export_pslist', artifacts='Windows.System.Pslist', expires=now() + 3600, pause=FALSE) AS Hunt FROM scope()"

# Export it once it has stopped
cd velo_to_so_full
python3 velastic_cli.py --config ../api_client.yaml \
  --es-url https://<elasticsearch-host>:9200 \
  --es-user <user> --es-password '<password>' \
  --hunt H.XXXXXXXX

# ...or keep exporting every finished export_* hunt
python3 velastic_cli.py --config ../api_client.yaml --es-url https://<elasticsearch-host>:9200 --watch

# GUI with the same options
python3 velastic_gui.py
```

Options can also live in `velo_to_so_full/velastic.yaml` (start from
[`velastic.example.yaml`](velo_to_so_full/velastic.example.yaml)), which never holds
the password; `VELO_ES_USER` and `VELO_ES_PASSWORD` work as environment
variables. All flags, mapping-file syntax and troubleshooting are in
[velo_to_so_full/USAGE.md](velo_to_so_full/USAGE.md).

## Supported artifacts

Hand-written mappings are included for:

- `Windows.System.Pslist`, `Linux.Sys.Pslist`
- `Windows.EventLogs.Evtx`
- `Windows.Forensics.Prefetch`, `Windows.Forensics.Usn`
- `Windows.Forensics.SRUM` (Application Resource Usage, Execution Stats,
  Network Connections, Network Usage)
- `Windows.System.Services`
- `Windows.Applications.Firefox.History`
- `Exchange.Windows.NTFS.Timestomp`
- `Custom.Velastic.Applications.IISLogs`, a custom IIS log artifact in
  [`custom-velo-hunts/`](custom-velo-hunts/) (upload it to Velociraptor first)

Generated mappings cover every other client artifact of the Velociraptor
server they were made from (built-in and Artifact Exchange ones), made on
2026-12-17 from the artifact definitions. Each lists every column found,
under a namespace named after the artifact (e.g. `windows_forensics_lnk.*`),
plus an ECS field where the type is certain. Most have not yet been run
against real hunt results: the comments at the top of a file say what to
check, and a multi-source artifact has one file per source
(`Artifact@Source.yaml`).

<details>
<summary>Generated mappings (531 artifacts, 992 files)</summary>

**Admin**

- `Admin.Client.Uninstall` (Debian, MacOS, RPMBased, Windows)
- `Admin.Client.UpdateClientConfig`
- `Admin.Client.Upgrade.Debian`
- `Admin.Client.Upgrade.RedHat`
- `Admin.Client.Upgrade.Windows`

**Demo**

- `Demo.Plugins.GUI`

**Elastic**

- `Elastic.EventLogs.Sysmon`

**Exchange**

- `Exchange.CyberTriage.Collector` (Get Collector File Metadata and Upload, Run Deployer Script)
- `Exchange.Detection.Application.CursedChrome`
- `Exchange.Docker.Image.Export`
- `Exchange.FreeBSD.Sys.Utx`
- `Exchange.Generic.Apache.AccessLogs`
- `Exchange.Generic.Client.ADStatus`
- `Exchange.Generic.Client.Defender.Health`
- `Exchange.Generic.Client.HW.Identification`
- `Exchange.Generic.Collection.UAC`
- `Exchange.Generic.CommonLogFormat.AccessLogs`
- `Exchange.Generic.Detection.Confluence_CVE_2023_22527`
- `Exchange.Generic.Detection.EffluenceWebshell`
- `Exchange.Generic.Detection.ManageEngineLog`
- `Exchange.Generic.Detection.WebShells` (FileSystemChanges, WindowsProcessCreation, YaraHits)
- `Exchange.Generic.Detection.Yara.PHP2Shell`
- `Exchange.Generic.Detection.log4jRCE`
- `Exchange.Generic.File.LineScan.RegexHunter`
- `Exchange.Generic.Forensics.CyLR`
- `Exchange.Generic.Forensics.VMWareInventory` (VMWare_Config_Audit)
- `Exchange.Generic.VSCode.Extensions`
- `Exchange.HashRunKeys`
- `Exchange.Linux.Applications.Docker.Ps`
- `Exchange.Linux.Applications.WgetHSTS`
- `Exchange.Linux.Carving.SSHLogs`
- `Exchange.Linux.Collection.Autoruns` (uploadAnacronFiles, uploadLinuxAtJobs, uploadLinuxSysVInit, uploadLinuxSystemdServices, uploadLinuxSystemdTimers, uploadXDGAutostartEntries)
- `Exchange.Linux.Collection.BrowserExtensions` (uploadChromePreferences, uploadChromiumBasedBrowsersExtensionActivitySQLiteDatabaseFile, uploadChromiumBasedBrowsersExtensions, uploadFirefoxAddOns)
- `Exchange.Linux.Collection.BrowserHistory` (uploadChromiumBasedBrowsersHistory, uploadFirefoxHistory, uploadOperaHistoryFile)
- `Exchange.Linux.Collection.CatScale`
- `Exchange.Linux.Collection.DBConfig` (uploadMongoDBConfigurationFile, uploadMongoDBLogFiles, uploadMySQLConfigurationFiles, uploadMySQLLogFiles, uploadOpenSearchLogFiles, uploadPostgreSQLConfigurationFiles, uploadPostgreSQLLogFiles, uploadRedisConfigFile, uploadRedisConfigurationFile, uploadRedisLogFiles)
- `Exchange.Linux.Collection.History` (uploadBashShellHistoryFile, uploadBourneShellHistoryFile, uploadFishShellHistoryFile, uploadLessHistoryFile, uploadMySQLHistoryFile, uploadNanoHistoryFile, uploadPostgreSQLHistoryFile, uploadPythonHistoryFile, uploadSQLiteHistoryFile, uploadZShellHistoryFile)
- `Exchange.Linux.Collection.NetworkConfig` (uploadDNSResolvConfFile, uploadHostAccessPolicyConfiguration, uploadIPTablesConfigFiles, uploadLinuxHostnameFile, uploadLinuxIgnoreICMPBroadcasts, uploadLinuxNetworkIpForwardingState, uploadLinuxNetworkPathFilteringSettings, uploadLinuxNetworkRedirectState, uploadLinuxProcArp, uploadLinuxSyncookieState, uploadUFWConfigFiles, uploadUnixHostsFile)
- `Exchange.Linux.Collection.SysConfig` (uploadAPTSources, uploadAPTTrustKeys, uploadCronAtAllowDenyFiles, uploadDebianPackagesStatus, uploadDebianVersion, uploadKernelModules, uploadLinuxASLREnabled, uploadLinuxCACertificates, uploadLinuxDHCPConfigurationFile, uploadLinuxDSDTTable, uploadLinuxFstab, uploadLinuxGrubConfiguration, uploadLinuxInitrdFiles, uploadLinuxIssueFile, uploadLinuxKernelBootloader, uploadLinuxKernelModuleRestrictions, uploadLinuxKernelModuleTaintStatus, uploadLinuxLSBInit, uploadLinuxLSBRelease, uploadLinuxLoaderSystemPreloadFile, uploadLinuxLocalTime, uploadLinuxNetworkManager, uploadLinuxPamConfigs, uploadLinuxPasswdFile, uploadLinuxProcMounts, uploadLinuxRelease, uploadLinuxRestrictedDmesgReadPrivileges, uploadLinuxRestrictedKernelPointerReadPrivileges, uploadLinuxRsyslogConfigs, uploadLinuxSSDTTables, uploadLinuxSecureFsLinks, uploadLinuxSecureSuidCoreDumps, uploadLinuxSysctlConfigurationFiles, uploadLinuxSyslogNgConfigs, uploadLinuxSystemdJournalConfig, uploadLinuxSystemdOSRelease, uploadLinuxTimezoneFile, uploadLinuxXinetd, uploadLocateDatabase, uploadLoginPolicyConfiguration, uploadNetgroupConfiguration, uploadNfsExportsFile, uploadNtpConfFile, uploadPCIDevicesInfoFiles, uploadSSHHostPubKeys, uploadSambaConfigFile, uploadSecretsServiceDatabaseFile, uploadSshdConfigFile, uploadUnixGroupsFile, uploadUnixLocalTimeConfigurationFile, uploadUnixPasswdFile, uploadUnixShadowFile, uploadUnixSudoersConfigurationFile, uploadYumSources)
- `Exchange.Linux.Collection.SysLogs` (uploadDebianPackagesLogFiles, uploadLinuxAuditLogs, uploadLinuxAuthLogs, uploadLinuxCronLogs, uploadLinuxDaemonLogFiles, uploadLinuxKernelLogFiles, uploadLinuxLatlogFiles, uploadLinuxMessagesLogFiles, uploadLinuxSudoReplayLogs, uploadLinuxSysLogFiles, uploadLinuxSystemdJournalLogs, uploadLinuxUtmpFiles, uploadLinuxWtmp, uploadSambaLogFiles, uploadUFWLogFile, uploadUnixUtmpFile)
- `Exchange.Linux.Collection.UserConfig` (uploadBashShellConfigurationFile, uploadCShellConfigurationFile, uploadChromePreferences, uploadFishShellConfigurationFile, uploadJupyterConfigFile, uploadKornShellConfigurationFile, uploadRHostsFile, uploadSSHAuthorizedKeysFiles, uploadSSHKnownHostsFiles, uploadSSHUserConfigFile, uploadShellLogoutFile, uploadShellProfileFile, uploadSignalApplicationContent, uploadTeeShellConfigurationFile, uploadZShellConfigurationFile)
- `Exchange.Linux.Debian.GPGKeys` (KeyringKeys)
- `Exchange.Linux.Detection.BruteForce` (brute_force_attempts.log, hits_login, red_zone_attempts.log)
- `Exchange.Linux.Detection.CVE20214034` (AuthLogs)
- `Exchange.Linux.Detection.CVE202514847.MongoBleed` (DockerMongoDBLogs, MongoDBLogAnalysis, RawConnectionEvents)
- `Exchange.Linux.Detection.CVE202685706.GitLabFileRead` (ExploitAttempts, RailsApiEvidence, TargetedFiles, VersionAssessment)
- `Exchange.Linux.Detection.ConfluenceLogs`
- `Exchange.Linux.Detection.CopyFail.Exploitation` (Journal, KernelLogs)
- `Exchange.Linux.Detection.IncorrectPermissions` (Discrepancies)
- `Exchange.Linux.Detection.MemFD` (findMemFD)
- `Exchange.Linux.Detection.SSHKeyFileCmd` (findSSHAuthKeyCmd)
- `Exchange.Linux.Detection.vRealizeLogInsightExploitation`
- `Exchange.Linux.ExtractKthread` (extractKthread)
- `Exchange.Linux.Forensics.EnvironmentVariables` (LoginScriptsDetection, ModifierDetection, NetworkUtilsDetection, ScriptingDetection)
- `Exchange.Linux.Forensics.ProcFD` (DeletedFiles, DeviceFiles, RegularFiles, Sockets)
- `Exchange.Linux.Forensics.RecentlyUsed` (Recent Entries)
- `Exchange.Linux.Forensics.Targets` (BootTargets, CertificateTargets, CronTargets, LogTargets, NetworkTargets, PackageTargets, ServiceTargets, SystemTargets, SystemVersionTargets, UserTargets)
- `Exchange.Linux.Kunai`
- `Exchange.Linux.LogAnalysis.ChopChopGo`
- `Exchange.Linux.Memory.AVML`
- `Exchange.Linux.Network.NM.Connections` (ActiveConnections, AvailableAccessPoints, ConnectionConfigs, Connections, DeviceStatus, SeenBSSIDs, State)
- `Exchange.Linux.Network.Nethogs`
- `Exchange.Linux.Network.Netstat.Watcher` (RemoteConnectionsDiffMonitor, RemoteConnectionsSnapshot)
- `Exchange.Linux.Persistence.LdPreload` (Environment Variable)
- `Exchange.Linux.Remediation.Quarantine.IPTables`
- `Exchange.Linux.Sys.APTHistory`
- `Exchange.Linux.Sys.Getcap`
- `Exchange.Linux.Sys.JournalCtl`
- `Exchange.Linux.Sys.Modinfo`
- `Exchange.Linux.Sys.SystemdTimer`
- `Exchange.Linux.Sysinternals.Sysmon`
- `Exchange.Linux.System.BashLogout`
- `Exchange.Linux.System.PAM`
- `Exchange.Linux.Volatility.Create.Profile`
- `Exchange.MacOS.Applications.Cache`
- `Exchange.MacOS.Applications.Firefox.History`
- `Exchange.MacOS.Applications.KnowledgeC` (Application Activities)
- `Exchange.MacOS.Applications.NetworkUsage`
- `Exchange.MacOS.Applications.Notes`
- `Exchange.MacOS.Applications.Safari.Downloads` (Downloads, Upload)
- `Exchange.MacOS.Applications.Safari.History` (History, Upload)
- `Exchange.MacOS.Applications.SavedState`
- `Exchange.MacOS.Collection.Aftermath`
- `Exchange.MacOS.Files.FileMonitor`
- `Exchange.MacOS.Forensics.ASL`
- `Exchange.MacOS.Logs.MacMonitor`
- `Exchange.MacOS.Network.ApplicationLayerFirewall`
- `Exchange.MacOS.Network.Bluetooth`
- `Exchange.MacOS.Network.DHCP` (Upload)
- `Exchange.MacOS.Network.LittleSnitch`
- `Exchange.MacOS.Network.RecentWifiNetworks`
- `Exchange.MacOS.ParallelsVM.SuspendedMemory` (ParallelsMemoryFiles, Uploads)
- `Exchange.MacOS.Sys.Automator` (Actions, Workflows)
- `Exchange.MacOS.Sys.BashHistory` (History, Sessions)
- `Exchange.MacOS.System.LocationServices`
- `Exchange.MacOS.System.Man`
- `Exchange.MacOS.System.MountedDiskImages`
- `Exchange.MacOS.UnifiedLogHunter`
- `Exchange.PSList.VTLookup`
- `Exchange.Server.Enrichment.Gimphash`
- `Exchange.Server.Utils.QuerySummary`
- `Exchange.Windows.ADCS.CertificateAuthority.EDB`
- `Exchange.Windows.ActiveDirectory.PrivilegedUsers`
- `Exchange.Windows.Analysis.Capa`
- `Exchange.Windows.Analysis.SuspiciousWMIConsumers`
- `Exchange.Windows.Applications.AnyDesk`
- `Exchange.Windows.Applications.AnyDesk.LogParser`
- `Exchange.Windows.Applications.Cylance` (Exploits, Scripts, Threats)
- `Exchange.Windows.Applications.DIEC`
- `Exchange.Windows.Applications.DefenderDHParser`
- `Exchange.Windows.Applications.DefenderHistory`
- `Exchange.Windows.Applications.DefenderQuarantineExtract`
- `Exchange.Windows.Applications.FTKImager`
- `Exchange.Windows.Applications.FreeFileSync` (FileUpload, GlobalInfo, Latest Data Transfer)
- `Exchange.Windows.Applications.GoodSync` (good_sync_account, sync files)
- `Exchange.Windows.Applications.LECmd`
- `Exchange.Windows.Applications.MouseWithoutBorders` (Configuration, ModuleInterfaceLogs, RuntimeLogs)
- `Exchange.Windows.Applications.OfficeMacros.MacroRaptor`
- `Exchange.Windows.Applications.OfficeServerCache`
- `Exchange.Windows.Applications.Tailscale` (Configuration, Logs, Partial File Transfers)
- `Exchange.Windows.AttackSimulation.AtomicRedTeam`
- `Exchange.Windows.Audit.CISCat_Lite` (CISOutput)
- `Exchange.Windows.Binary.Exports`
- `Exchange.Windows.Bulk.File`
- `Exchange.Windows.Carving.BRc4`
- `Exchange.Windows.Carving.BumbleBee`
- `Exchange.Windows.Carving.Qakbot`
- `Exchange.Windows.Carving.SquirrelWaffle`
- `Exchange.Windows.Carving.SystemBC`
- `Exchange.Windows.Detection.BruteRatel`
- `Exchange.Windows.Detection.HttpSysListeners` (QueueHandles, RequestQueues)
- `Exchange.Windows.Detection.HyperV` (Microsoft-Windows-Hyper-V-VMMS-Admin, Microsoft-Windows-VHDMP-Operational)
- `Exchange.Windows.Detection.ISOMount`
- `Exchange.Windows.Detection.IdatLoader`
- `Exchange.Windows.Detection.LOLBins`
- `Exchange.Windows.Detection.LotusBlossom.Chrysalis` (Chrysalis network indicators, Disk YARA, Suspicious files, Warbird clipc.dll)
- `Exchange.Windows.Detection.MagicWeb` (BinaryPayload)
- `Exchange.Windows.Detection.Malfind`
- `Exchange.Windows.Detection.MoveIt` (Evtx, Yara)
- `Exchange.Windows.Detection.MsdtFollina`
- `Exchange.Windows.Detection.Ntdsutil`
- `Exchange.Windows.Detection.Onenote`
- `Exchange.Windows.Detection.PipeHunter`
- `Exchange.Windows.Detection.PrefetchHunter`
- `Exchange.Windows.Detection.PrintNightmare`
- `Exchange.Windows.Detection.ProxyHunter` (ActiveConnections, PortProxy)
- `Exchange.Windows.Detection.ProxyLogon.ProxyShell`
- `Exchange.Windows.Detection.PublicIP`
- `Exchange.Windows.Detection.ReflectedAssemblies` (Module Methods)
- `Exchange.Windows.Detection.RemoteIconForcedAuth`
- `Exchange.Windows.Detection.ScmanagerBackdoor`
- `Exchange.Windows.Detection.SmoothOperator` (AMCache, VAD - 3CX process)
- `Exchange.Windows.Detection.SysAid` (Disk.Ntfs, Evtx.Defender, Evtx.NetworkIOC, Evtx.Powershell, Forensic.Usn, Yara.Process)
- `Exchange.Windows.Detection.TeamViewerLanguage`
- `Exchange.Windows.Detection.Termsrv` (Services, VAD, Yara.NTFS)
- `Exchange.Windows.Detection.UnattendXML`
- `Exchange.Windows.Detection.WS_FTP` (Evtx, Yara)
- `Exchange.Windows.Detection.WonkaVision` (RunWonkaVison)
- `Exchange.Windows.ESET.Logs` (Antivirus, BlockedFiles, DeviceControl, FilteredWebsites, Firewall, HIPS)
- `Exchange.Windows.EventLogs.Aurora`
- `Exchange.Windows.EventLogs.Bitsadmin`
- `Exchange.Windows.EventLogs.Chainsaw`
- `Exchange.Windows.EventLogs.CondensedAccountUsage`
- `Exchange.Windows.EventLogs.DeepBlueCLI`
- `Exchange.Windows.EventLogs.EvtxHussar` (Accounts_UsersRelatedOperations, Antivirus_Symantec, Antivirus_WindowsDefender, Audit_LogCleared, Audit_PolicyChanges, BootupRestartShutdown, Logons, Powershell_Events, Powershell_ScriptblocksSummary, Processes, RDP, SMB_ClientDestinations, SMB_ServerAccessAudit, SMB_ServerModifications, ScheduledTasks_CreationModification, ScheduledTasks_Execution, Services, WinRM, WindowsFirewall)
- `Exchange.Windows.EventLogs.Hayabusa` (Results, Upload)
- `Exchange.Windows.EventLogs.Hayabusa.Takajo` (Upload)
- `Exchange.Windows.EventLogs.LogonSessions`
- `Exchange.Windows.EventLogs.MoveIt`
- `Exchange.Windows.EventLogs.RDPClientActivity`
- `Exchange.Windows.EventLogs.RPCFirewall`
- `Exchange.Windows.EventLogs.RecordIDCheck`
- `Exchange.Windows.EventLogs.RemoteAccessVPN` (NPS Server, VPN Clients, VPN Server)
- `Exchange.Windows.EventLogs.WonkaVision`
- `Exchange.Windows.EventLogs.Zircolite`
- `Exchange.Windows.Forensics.AdvancedPortScanner` (AdvancedPortScanner, State)
- `Exchange.Windows.Forensics.AngryIPScanner`
- `Exchange.Windows.Forensics.Clipboard`
- `Exchange.Windows.Forensics.FileZilla` (FileZilla, Queue_SQLITE3, RecentServers)
- `Exchange.Windows.Forensics.Jumplists_JLECmd`
- `Exchange.Windows.Forensics.NotificationsDatabase`
- `Exchange.Windows.Forensics.OneNoteHunt` (FileSummary, ImageSignatureHits, KeywordHits)
- `Exchange.Windows.Forensics.PersistenceSniper`
- `Exchange.Windows.Forensics.RecentFileCache`
- `Exchange.Windows.Forensics.SoftPerfectNetworkScanner`
- `Exchange.Windows.Forensics.TabState`
- `Exchange.Windows.Forensics.ThumbCache`
- `Exchange.Windows.Forensics.Trawler`
- `Exchange.Windows.Forensics.UEFI.BootApplication` (AllParsed)
- `Exchange.Windows.Generic.Internet.BlockAccess`
- `Exchange.Windows.Hunter.Yara.LOLDrivers` (MalwareYaraRule, VulnerabilityYaraRule)
- `Exchange.Windows.Install.Wazuh.Agent` (Install)
- `Exchange.Windows.Kerberos.GoldenTicketTriage` (CacheTickets, SessionTickets)
- `Exchange.Windows.LastDomainUsers`
- `Exchange.Windows.Memory.DotnetDumper` (Modules, PatchDetection)
- `Exchange.Windows.Memory.HollowsHunter` (Output, Summary, Uploads)
- `Exchange.Windows.Memory.InjectedThreadEx` (RawResults)
- `Exchange.Windows.Memory.Mem2Disk`
- `Exchange.Windows.MobaXterm.Passwords`
- `Exchange.Windows.Mounted.Mass.Storage`
- `Exchange.Windows.NTFS.MFT.HiveNightmare`
- `Exchange.Windows.Office.MRU`
- `Exchange.Windows.Persistence.VscodeTasks`
- `Exchange.Windows.Registry.AteraNetworks`
- `Exchange.Windows.Registry.Bulk.ComputerName`
- `Exchange.Windows.Registry.COMAutoApprovalList`
- `Exchange.Windows.Registry.CVE_2021_40444`
- `Exchange.Windows.Registry.CapabilityAccessManager`
- `Exchange.Windows.Registry.CortexEDRDisabled`
- `Exchange.Windows.Registry.DefenderConfig`
- `Exchange.Windows.Registry.Domain`
- `Exchange.Windows.Registry.HVCI`
- `Exchange.Windows.Registry.HiddenUsers`
- `Exchange.Windows.Registry.NetshHelperDLLs`
- `Exchange.Windows.Registry.PrintNightmare`
- `Exchange.Windows.Registry.ScheduledTasks`
- `Exchange.Windows.Registry.TaskCache.HiddenTasks`
- `Exchange.Windows.Remediation.Glob`
- `Exchange.Windows.Remediation.PrintSpooler`
- `Exchange.Windows.Remediation.Process`
- `Exchange.Windows.Remediation.Registry`
- `Exchange.Windows.Scanner.Yara.Parsed`
- `Exchange.Windows.Services.Hijacking`
- `Exchange.Windows.Ssh.AuthorizedKeys` (Admin Keys, User Keys)
- `Exchange.Windows.Sys.BitLocker`
- `Exchange.Windows.Sys.LoggedInUsers`
- `Exchange.Windows.Sysinternals.Autoruns.Filtered`
- `Exchange.Windows.Sysinternals.PSShutdown`
- `Exchange.Windows.Sysinternals.SysmonArchive`
- `Exchange.Windows.System.AccessControlList`
- `Exchange.Windows.System.AppCompatPCA`
- `Exchange.Windows.System.AppCompatPCAExtend` (AppLaunchDic, GeneralDB)
- `Exchange.Windows.System.AutoLoggerDiagtrackListener`
- `Exchange.Windows.System.BinaryVersion`
- `Exchange.Windows.System.IsClrProcess`
- `Exchange.Windows.System.PowerEfficiencyDiagnostics`
- `Exchange.Windows.System.Powershell.ISEAutoSave` (UserConfig)
- `Exchange.Windows.System.PrinterDriver` (BinaryCheck)
- `Exchange.Windows.System.Recall.AllWindowEvents`
- `Exchange.Windows.System.Recall.WindowCaptureEvent`
- `Exchange.Windows.System.Services.SliverPsexec` (Sliver PsExec - Service Installed Event Log, Sliver PsExec - Services Registry Key)
- `Exchange.Windows.System.WMIProviders`
- `Exchange.Windows.System.WindowsErrorReporting` (AppCrashReport, WERInternalMetadata)
- `Exchange.Windows.Timeline.Prefetch.Improved`
- `Exchange.Windows.Triage.HighValueMemory`
- `Exchange.Windows.Triage.ScreenConnect` (Files, SecurityEvents, UserXml, Webshells, WebshellsUsn)
- `Exchange.Windows.Triage.Sysmon`
- `Exchange.Windows.Veeam.RestorePoints.BackupFiles`
- `Exchange.Windows.Veeam.RestorePoints.MetadataFiles`
- `Exchange.Windows.Vhdx.Sys.Users`
- `Exchange.Windows.Vhdx.VirtualClientRemover`
- `Exchange.Windows.Vhdx.VirtualClientRunner`
- `Exchange.Windows.WinSCP.Passwords`

**Generic**

- `Generic.Apache.AccessLogs`
- `Generic.Applications.Chrome.SessionStorage`
- `Generic.Applications.Office.Keywords`
- `Generic.Client.CleanupTemp`
- `Generic.Client.DiskSpace`
- `Generic.Client.DiskUsage`
- `Generic.Client.Info` (BasicInformation, DetailedInfo, LinuxInfo, Users, WindowsInfo)
- `Generic.Client.LocalLogsRetrieve`
- `Generic.Client.Profile` (AllQueries, Goroutines, Memory, RunningQueries)
- `Generic.Client.Rekey`
- `Generic.Client.Trace`
- `Generic.Collectors.File` (All Matches Metadata, Uploads)
- `Generic.Collectors.SQLECmd` (4K Video Downloader; API Keys; Accounts; Activity; Activity Operation; Activity Package Id; Another Customers table query; App Settings; Bitdefender Antiphishing DB; Bitdefender RansomwareRecover DB Files; Bitdefender cache DB; Bitdefender es DB; Bookmarks; Calls; Chat Messages; Chats; Chromium Browser Autofill Entries; Chromium Browser Autofill Profiles; Chromium Browser Cookies; Chromium Browser Downloads; Chromium Browser Favicons; Chromium Browser History; Chromium Browser Keyword Searches; Chromium Browser Masked Credit Cards; Chromium Browser Media History Playback; Chromium Browser Media History Playback Session; Chromium Browser Network Action Predictor; Chromium Browser Shortcuts; Chromium Browser Top Sites; Company names; Customers table users; Cylance AddFileInfo; Cylance Analyzed Cache; Cylance Quarantine; DB Settings; Distinct descriptions; Drobpox; Dropbox; Dropbox Aggregation database; Dropbox Icon DB; Dropbox Non-Local Resources; Dropbox Recent Items; Dropbox SFJ Resources; Dropbox Starred Items; Dropbox Sync History; Dropbox Tray Thumbnails; Edge Browser Collections - Collections, Items, and Comments; Entries; File List; FileZilla Client Queue; Files; Firefox Cookies; Firefox Downloads; Firefox Favicons; Firefox Form History; Folder List; Google Drive CloudGraphDB; Google Drive FS Changes; Google Drive SnapshotDB - Cloud Files; Google Drive SnapshotDB - Local Files; Google Drive SnapshotDB - Volume Info; Google Drive Sync Config Database; Google Drive for Desktop Metadata; History; Ivanti; JoinExample; Joined PropertyStore Metadata; Knowledge Stacks; Make and model; Microsoft Sticky Notes; Nessus Preferences Database; Order payment type and amount, ordered; Simple Sticky Notes DB; SomeThingElse; SystemIndex Gthr; SystemIndex GthrAppOwner; SystemIndex GthrPth; SystemIndex Properties; SystemIndex PropertyStore; SystemIndex PropertyStore Metadata; TeraCopy History; TeraCopy History Log; TeraCopy MainDB; WebAssistdatabase Navigation History; Windows EventTranscript.db BrowsingHistory; Windows EventTranscript.db Device Connectivity and Configuration; Windows EventTranscript.db Inking Typing and Speech Utterance; Windows EventTranscript.db Product and Service Usage; Windows EventTranscript.db Software Setup and Inventory; Windows EventTranscript.db_ProductandServicePerformance; Windows Notifications; Windows Photos Folders; Windows Photos Items; Windows Update Store.db; Windows Your Phone Contacts Database; Windows Your Phone Notifications Database; Windows Your Phone Phone Database SMS Messages; Windows Your Phone Photos Database; Windows Your Phone Settings Database; Windows Your Phone Subscription Info)
- `Generic.Detection.HashHunter`
- `Generic.Detection.Logs`
- `Generic.Detection.Yara.Glob`
- `Generic.Detection.Yara.Zip`
- `Generic.Forensic.Carving.URLs`
- `Generic.Forensic.LocalHashes.Glob`
- `Generic.Forensic.LocalHashes.Init`
- `Generic.Forensic.LocalHashes.Query`
- `Generic.Forensic.SQLiteHunter` (AllFiles, Chromium Browser Autofill_Masked Credit Cards, Chromium Browser Autofill_Profiles, Chromium Browser Bookmarks, Chromium Browser Extensions, Chromium Browser Favicons, Chromium Browser History_Downloads, Chromium Browser History_Keywords, Chromium Browser History_Visits, Chromium Browser Media_History, Chromium Browser Media_Playback Session, Chromium Browser Network_Predictor, Chromium Browser Notifications_App Banners, Chromium Browser Notifications_Notification Interactions, Chromium Browser Notifications_Notification Preferences, Chromium Browser Notifications_Site Engagements, Chromium Browser Shortcuts, Chromium Browser Top Sites, Chromium Browser_Cookies, Chromium Sessions_Sessions, Edge Browser Autofill_CombinedAutofill, Edge Browser Navigation History_Navigation History, Firefox Cookies, Firefox Downloads, Firefox Favicons, Firefox Form History, Firefox Places, Firefox Places_Downloads, Firefox Places_History, IE or Edge WebCacheV01_All Data, IE or Edge WebCacheV01_Highlights, MacOS Applications Cache, MacOS NetworkUsage, MacOS Notes, MacOS XProtect Detections, Windows Activities Cache_ActivityPackageId, Windows Activities Cache_Clipboard, Windows Search Service_BrowsingActivity, Windows Search Service_SystemIndex_Gthr, Windows Search Service_SystemIndex_GthrPth, Windows Search Service_SystemIndex_PropertyStore, Windows Search Service_SystemIndex_PropertyStore_Highlights, Windows Search Service_UserActivityLogging, iMessage_Profiles)
- `Generic.Forensic.Timeline`
- `Generic.Network.InterfaceAddresses`
- `Generic.System.EfiSignatures` (Certificates, Hashes)
- `Generic.System.HostsFile` (Hosts, HostsFlattened)
- `Generic.System.ProcessSiblings`
- `Generic.System.Pstree`
- `Generic.Utils.DeadDiskRemapping`
- `Generic.Utils.FetchBinary`

**Linux**

- `Linux.Applications.Chrome.Extensions`
- `Linux.Applications.Chrome.Extensions.Upload`
- `Linux.Applications.Docker.Info`
- `Linux.Applications.Docker.Version`
- `Linux.Debian.AptSources` (Sources, SourcesCacheFiles, SourcesFlattened)
- `Linux.Debian.Packages` (DebPackages, Snaps)
- `Linux.Detection.AnomalousFiles`
- `Linux.Detection.Yara.Glob`
- `Linux.Detection.Yara.Process`
- `Linux.Forensics.ImmutableFiles`
- `Linux.Forensics.Journal` (Uploads)
- `Linux.Mounts`
- `Linux.Network.Netstat`
- `Linux.Network.NetstatEnriched`
- `Linux.Network.PacketCapture`
- `Linux.Proc.Arp`
- `Linux.Proc.Modules`
- `Linux.RHEL.Packages`
- `Linux.Remediation.Quarantine`
- `Linux.Search.FileFinder`
- `Linux.Sigma.Base`
- `Linux.Sigma.Base.CaptureTestSet` (MatchingSources)
- `Linux.Sigma.Base.ReplayTestSet`
- `Linux.Sigma.EBPFBase.ReplayTestSet`
- `Linux.Sigma.Triage`
- `Linux.Ssh.AuthorizedKeys`
- `Linux.Ssh.KnownHosts` (HostPublicKeys)
- `Linux.Ssh.PrivateKeys`
- `Linux.SuSE.Packages`
- `Linux.Sys.ACPITables`
- `Linux.Sys.BashHistory`
- `Linux.Sys.BashShell`
- `Linux.Sys.CPUTime`
- `Linux.Sys.Crontab` (CronScripts, CronTabs, Uploaded)
- `Linux.Sys.Groups`
- `Linux.Sys.LastUserLogin`
- `Linux.Sys.LogGrep`
- `Linux.Sys.LogHunter`
- `Linux.Sys.Maps`
- `Linux.Sys.SUID`
- `Linux.Sys.Services`
- `Linux.Sys.Users`
- `Linux.Syslog.SSHLogin`
- `Linux.Triage.ProcessMemory`
- `Linux.Users.InteractiveUsers`
- `Linux.Users.RootUsers`
- `Linux.Utils.InstallDeb`

**MacOS**

- `MacOS.Applications.Chrome.History`
- `MacOS.Applications.MRU`
- `MacOS.Detection.Autoruns` (LaunchAgentsDaemons, LoginItems, MiscItems, Sandboxed Loginitems, ScriptingAdditions, StartupItems, crontabs)
- `MacOS.Detection.InstallHistory` (Install History)
- `MacOS.Detection.Yara.Glob`
- `MacOS.Detection.Yara.Process`
- `MacOS.Forensics.AppleDoubleZip`
- `MacOS.Forensics.FSEvents`
- `MacOS.Network.Netstat`
- `MacOS.Network.PacketCapture`
- `MacOS.Search.FileFinder`
- `MacOS.Sys.Pslist`
- `MacOS.System.Dock`
- `MacOS.System.Packages`
- `MacOS.System.Plist`
- `MacOS.System.QuarantineEvents`
- `MacOS.System.TCC`
- `MacOS.System.TimeMachine`
- `MacOS.System.Users`
- `MacOS.System.Wifi`

**Nester**

- `Nester.Exchange.Windows.Forensics.Clipboard`

**Network**

- `Network.ExternalIpAddress`

**Rapid7Labs**

- `Rapid7Labs.Generic.Detection.CVE2024_3400`
- `Rapid7Labs.Generic.Detection.TomcatCVE`
- `Rapid7Labs.Generic.Detection.VelociraptorInception` (EventLogs, ProcessYara, Registry)
- `Rapid7Labs.Generic.Detection.XZ` (MacOSBrew)
- `Rapid7Labs.Windows.Detection.CVE_2024_37085` (GroupMembership)
- `Rapid7Labs.Windows.Detection.Cleo_CVE_2024_50623` (DBGLogFile, USNJ, XmlFileNames, Yara Disk, Yara Memory)
- `Rapid7Labs.Windows.Detection.ClickFix` (Defender, PrefetchHunter Powershell from Mshta, Triage Package)
- `Rapid7Labs.Windows.Detection.Sharepoint_CVE_2024_38094`

**Server**

- `Server.Utils.DeleteFavoriteFlow`

**System**

- `System.VFS.DownloadFile`
- `System.VFS.ListDirectory` (Listing, Stats)

**Triage**

- `Triage.Collection.Upload`
- `Triage.Collection.UploadTable`

**Windows**

- `Windows.ActiveDirectory.BloodHound`
- `Windows.Analysis.EvidenceOfDownload`
- `Windows.Analysis.EvidenceOfExecution` (Amcache, Prefetch, Recent Apps, ShimCache, Timeline, UserAssist)
- `Windows.Applications.ChocolateyPackages`
- `Windows.Applications.Chrome.Cookies`
- `Windows.Applications.Chrome.Extensions`
- `Windows.Applications.Chrome.History`
- `Windows.Applications.Edge.Favicons`
- `Windows.Applications.Edge.History`
- `Windows.Applications.Firefox.Downloads`
- `Windows.Applications.IISLogs`
- `Windows.Applications.MegaSync` (LogFiles)
- `Windows.Applications.NirsoftBrowserViewer`
- `Windows.Applications.OfficeMacros`
- `Windows.Applications.SBECmd` (Uploads)
- `Windows.Applications.TeamViewer.Incoming`
- `Windows.Attack.ParentProcess`
- `Windows.Attack.Prefetch`
- `Windows.Attack.UnexpectedImagePath`
- `Windows.Carving.CobaltStrike`
- `Windows.Carving.USN`
- `Windows.Collectors.File` (All Matches Metadata, Uploads)
- `Windows.Detection.Amcache`
- `Windows.Detection.BinaryHunter`
- `Windows.Detection.BinaryRename`
- `Windows.Detection.EnvironmentVariables`
- `Windows.Detection.ForwardedImports`
- `Windows.Detection.Impersonation`
- `Windows.Detection.Mutants` (Handles, ObjectTree)
- `Windows.Detection.TemplateInjection`
- `Windows.Detection.Yara.Device`
- `Windows.Detection.Yara.Glob`
- `Windows.Detection.Yara.NTFS`
- `Windows.Detection.Yara.PhysicalMemory`
- `Windows.Detection.Yara.Process`
- `Windows.Detection.Yara.UEFI`
- `Windows.ETW.DotNetRundown`
- `Windows.ETW.ViewSessions`
- `Windows.EventLogs.AlternateLogon`
- `Windows.EventLogs.Cleared`
- `Windows.EventLogs.DHCP` (AssignedDHCP, RejectedDHCP)
- `Windows.EventLogs.EvtxHunter`
- `Windows.EventLogs.ExplicitLogon`
- `Windows.EventLogs.Kerberoasting`
- `Windows.EventLogs.Modifications` (Channels, Providers)
- `Windows.EventLogs.PowershellModule`
- `Windows.EventLogs.PowershellScriptblock`
- `Windows.EventLogs.RDPAuth`
- `Windows.EventLogs.ScheduledTasks`
- `Windows.EventLogs.ServiceCreationComspec` (ServiceCreation)
- `Windows.EventLogs.Symantec`
- `Windows.EventLogs.Telerik`
- `Windows.Forensics.Bam`
- `Windows.Forensics.BulkExtractor` (FindResults, Upload)
- `Windows.Forensics.CertUtil`
- `Windows.Forensics.FilenameSearch`
- `Windows.Forensics.JumpLists`
- `Windows.Forensics.Lnk`
- `Windows.Forensics.PartitionTable`
- `Windows.Forensics.Pst`
- `Windows.Forensics.RDPCache` (Parsed, TargetFiles)
- `Windows.Forensics.RecentApps`
- `Windows.Forensics.RecycleBin`
- `Windows.Forensics.SAM` (CreateTimes, Parsed)
- `Windows.Forensics.SRUM` (Upload)
- `Windows.Forensics.Shellbags`
- `Windows.Forensics.SolarwindsSunburst`
- `Windows.Forensics.Timeline`
- `Windows.Forensics.UEFI`
- `Windows.Forensics.UserAccessLogs` (Chained Databases, Clients, DNS, RoleIds, SystemIdentity, Uploads, VIRTUALMACHINES)
- `Windows.Hayabusa.Rules`
- `Windows.KapeFiles.Remapping`
- `Windows.KapeFiles.Targets` (All File Metadata, Uploads)
- `Windows.Memory.Acquisition`
- `Windows.Memory.Intezer`
- `Windows.Memory.PEDump`
- `Windows.Memory.ProcessDump`
- `Windows.Memory.ProcessInfo`
- `Windows.NTFS.ADSHunter`
- `Windows.NTFS.ExtendedAttributes`
- `Windows.NTFS.I30` (AnalyzeI30, UploadI30Streams)
- `Windows.NTFS.MFT`
- `Windows.NTFS.Recover` (Upload)
- `Windows.Network.ArpCache`
- `Windows.Network.InterfaceAddresses`
- `Windows.Network.ListeningPorts`
- `Windows.Network.Netstat`
- `Windows.Network.NetstatEnriched` (Netstat)
- `Windows.Network.PacketCapture`
- `Windows.Packs.LateralMovement` (AlternateLogon, AmCache, BAM, ShimCache, WMIC)
- `Windows.Packs.Persistence` (Debug Bootstraping, Startup Items, WMI Event Filters)
- `Windows.Persistence.Debug`
- `Windows.Persistence.PermanentWMIEvents`
- `Windows.Persistence.PowershellProfile`
- `Windows.Persistence.PowershellRegistry`
- `Windows.Persistence.Wow64cpu`
- `Windows.Registry.AppCompatCache`
- `Windows.Registry.BackupRestore`
- `Windows.Registry.EnableUnsafeClientMailRules`
- `Windows.Registry.EnabledMacro`
- `Windows.Registry.MountPoints2`
- `Windows.Registry.NTUser`
- `Windows.Registry.NTUser.Upload`
- `Windows.Registry.PortProxy` (PortProxy)
- `Windows.Registry.PuttyHostKeys`
- `Windows.Registry.RDP` (Mru, Servers)
- `Windows.Registry.RecentDocs`
- `Windows.Registry.Sysinternals.Eulacheck` (RawRegistry, RegistryAPI)
- `Windows.Registry.UserAssist`
- `Windows.Registry.WDigest`
- `Windows.Remediation.Quarantine`
- `Windows.Remediation.ScheduledTasks`
- `Windows.Remediation.Sinkhole`
- `Windows.Search.FileFinder`
- `Windows.Search.SMBFileFinder`
- `Windows.Search.VSS`
- `Windows.Search.WSLFileFinder`
- `Windows.Search.Yara`
- `Windows.Sigma.Base`
- `Windows.Sigma.Base.CaptureTestSet` (MatchingSources)
- `Windows.Sigma.Base.ReplayTestSet`
- `Windows.Sigma.BaseVQL`
- `Windows.Sigma.ETWBase.ReplayTestSet`
- `Windows.Sigma.EventLogs`
- `Windows.Sigma.Events.ReplayTestSet`
- `Windows.Sigma.Triage`
- `Windows.Sys.AllUsers`
- `Windows.Sys.AppcompatShims`
- `Windows.Sys.CertificateAuthorities`
- `Windows.Sys.DiskInfo`
- `Windows.Sys.Drivers` (RunningDrivers, SignedDrivers)
- `Windows.Sys.FirewallRules`
- `Windows.Sys.Interfaces`
- `Windows.Sys.PhysicalMemoryRanges`
- `Windows.Sys.Programs`
- `Windows.Sys.StartupItems`
- `Windows.Sys.Users`
- `Windows.Sysinternals.Autoruns`
- `Windows.Sysinternals.SysmonInstall`
- `Windows.System.Amcache` (File, InventoryApplicationFile)
- `Windows.System.AuditPolicy`
- `Windows.System.CatFiles`
- `Windows.System.CmdShell`
- `Windows.System.CriticalServices`
- `Windows.System.DLLs`
- `Windows.System.DNSCache`
- `Windows.System.DomainRole`
- `Windows.System.Handles`
- `Windows.System.HostsFile`
- `Windows.System.LocalAdmins`
- `Windows.System.PowerShell`
- `Windows.System.Powershell.ModuleAnalysisCache`
- `Windows.System.Powershell.PSReadline` (Upload)
- `Windows.System.RootCAStore`
- `Windows.System.SVCHost`
- `Windows.System.Shares`
- `Windows.System.Signers`
- `Windows.System.TaskScheduler` (Analysis)
- `Windows.System.UntrustedBinaries`
- `Windows.System.VAD`
- `Windows.System.VBScript`
- `Windows.System.WMIQuery`
- `Windows.Timeline.MFT`
- `Windows.Timeline.Prefetch`
- `Windows.Timeline.Registry.RunMRU`
- `Windows.Triage.SDS`

</details>

To add an artifact, drop a `<Artifact.Name>.yaml` into `mappings/elasticsearch/` (see
`Windows.System.Pslist.yaml` for a worked example) or use the GUI's mapping
editor. Artifacts without a mapping are not exported.
[CONTRIBUTING.md](CONTRIBUTING.md) lists every file a new mapping or rule
touches; the tests check that none was missed.

## Detection rules

[`detection-rules/`](detection-rules/) has one folder per rule, each with a
README (what it detects, the query, Kibana settings, the data it needs, test
results and limits):

- `confirmed/`: created and run in Kibana, with the rule's Kibana export
  (`rule.ndjson`) to import under Security → Rules → Import rules.
- `proposed/`: written but not yet run on real data, including rules for the
  NemesIIS IIS/ASP.NET exploit (CVE-2026-142748).

The files are made for Elastic 8.0 or later; rule 5 (ES|QL) needs 8.11.
Rules arrive switched off: enable them after the import.

To compare the rules in Kibana with this folder and copy them either way, one
or all of them, use the GUI's Detection rules window or `--rules-list`,
`--rules-export` and `--rules-import`
([how](velo_to_so_full/USAGE.md#detection-rules-copy-them-from-kibana)).

The [index](detection-rules/README.md) lists them all, with the conventions
they share.

## Tests

```bash
cd velo_to_so_full && pytest -v
```

## Known limitations

- A hunt is exported only once it has stopped. Watch mode stops it when every
  online client has answered; otherwise it stops when it expires.
- After a data-stream rollover, re-exporting a hunt can create duplicates.
- Changing a field's type in a mapping needs a `POST <data-stream>/_rollover`
  before it takes effect.

## Security

`api_client.yaml` (and any Velociraptor client config) contains a private key
and certificates. They are gitignored: never commit or share them.
[`api_client.example.yaml`](api_client.example.yaml) shows the layout with
placeholders. To report a
security problem, see [SECURITY.md](SECURITY.md).

## License

[Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for attributions and
trademarks.
