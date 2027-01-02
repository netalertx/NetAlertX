<?php
  require 'php/templates/header.php';
?>

<!-- Page ------------------------------------------------------------------ -->
<div class="content-wrapper" id="maintenancePage">

<!-- Main content ---------------------------------------------------------- -->
<section class="content">

<script>
  showSpinner();
</script>

      <div class="row">
          <div class="col-md-12">
          <div class="box" id="Maintain-Status">
              <div class="box-header with-border">
                <h3 class="box-title">
                  <i class="fa fa-display"></i>
                  <?= lang('Maintenance_Status');?>
                </h3>
              </div>
              <div class="box-body" style="padding-bottom: 5px;">
                <div class="db_info_table">
                    <div class="db_info_table_row">
                        <div class="db_info_table_cell" style="min-width: 140px"><?= lang('Maintenance_version');?>
                          <a href="https://docs.netalertx.com/VERSIONS" target="_blank"> <span><i class="fa fa-circle-question"></i></a></span>
                        </div>
                        <div class="db_info_table_cell">
                        <div class="version" id="version" data-build-time="">
                          <span id="new-version-text" class="myhidden"><i class="fa-solid fa-rocket fa-beat"></i>
                            <?php echo lang('Maintenance_new_version');?> </span> <span id="current-version-text" class="myhidden">
                            <?php echo lang('Maintenance_current_version') ;?> </span> <span id="version-check-disabled-text" class="myhidden">
                            <?php echo lang('Maintenance_version_check_disabled') ;?> </span>

                        </div>
                        </div>
                    </div>
                    <div class="db_info_table_row">
                        <div class="db_info_table_cell" style="min-width: 140px"><?= lang('Maintenance_built_on');?></div>
                        <div class="db_info_table_cell">
                            <span data-plc="build-timestamp"></span>
                        </div>
                    </div>
                    <div class="db_info_table_row">
                        <div class="db_info_table_cell" style="min-width: 140px"><?= lang('Maintenance_Running_Version');?></div>
                        <div class="db_info_table_cell">
                          <span data-plc="version"></span>
                        </div>
                    </div>
                </div>
              </div>
              <!-- /.box-body -->
            </div>
          </div>
      </div>

    <div class="nav-tabs-custom">
      <ul class="nav nav-tabs">
        <li class="active">
          <a id="tab_DBTools_id" href="#tab_DBTools" data-toggle="tab">
            <i class="fa fa-toolbox"></i>
            <?= lang('Maintenance_Tools_Tab_Tools');?>
          </a>
        </li>
        <li>
          <a id="tab_BackupRestore_id" href="#tab_BackupRestore" data-toggle="tab">
            <i class="fa fa-file-shield"></i>
            <?= lang('Maintenance_Tools_Tab_BackupRestore');?>
          </a>
        </li>
        <li>
          <a id="tab_Logging_id" href="#tab_Logging" data-toggle="tab">
            <i class="fa fa-triangle-exclamation"></i>
            <?= lang('Maintenance_Tools_Tab_Logging');?>
          </a>
        </li>
        <li>
          <a id="tab_multiEdit_id" href="#tab_multiEdit" data-toggle="tab">
            <i class="fa fa-pencil pointer" ></i>
            <?= lang('Device_MultiEdit');?>
          </a>
        </li>
      </ul>
    <div class="tab-content spinnerTarget">
        <div class="tab-pane active" id="tab_DBTools">
          <?php require 'php/templates/skel_tab_maint_dbtools.php'; ?>
          <div class="db_info_table">
              <div class="db_info_table_row">
                  <div class="db_tools_table_cell_a" >
                      <button type="button" class="btn btn-default pa-btn pa-btn-delete bg-red dbtools-button" id="btnDeleteMAC" onclick="askDeleteDevicesWithEmptyMACs()"><?= lang('Maintenance_Tool_del_empty_macs');?></button>
                  </div>
                  <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_del_empty_macs_text');?></div>
              </div>
              <div class="db_info_table_row">
                  <div class="db_tools_table_cell_a" >
                      <button type="button" class="btn btn-default pa-btn pa-btn-delete bg-red dbtools-button" id="btnDeleteMAC" onclick="askDeleteAllDevices()"><?= lang('Maintenance_Tool_del_alldev');?></button>
                  </div>
                  <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_del_alldev_text');?></div>
              </div>
              <div class="db_info_table_row">
                  <div class="db_tools_table_cell_a" >
                      <button type="button" class="btn btn-default pa-btn pa-btn-delete bg-red dbtools-button" id="btnDeleteUnknown" onclick="askDeleteUnknown()"><?= lang('Maintenance_Tool_del_unknowndev');?></button>
                  </div>
                  <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_del_unknowndev_text');?></div>
              </div>
              <div class="db_info_table_row">
                  <div class="db_tools_table_cell_a" >
                      <button type="button" class="btn btn-default pa-btn pa-btn-delete bg-red dbtools-button" id="btnDeleteEvents" onclick="askDeleteEvents()"><?= lang('Maintenance_Tool_del_allevents');?></button>
                  </div>
                  <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_del_allevents_text');?></div>
              </div>
              <div class="db_info_table_row">
                  <div class="db_tools_table_cell_a" >
                      <button type="button" class="btn btn-default pa-btn pa-btn-delete bg-red dbtools-button" id="btnDeleteEvents30" onclick="askDeleteEvents30()"><?= lang('Maintenance_Tool_del_allevents30');?></button>
                  </div>
                  <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_del_allevents30_text');?></div>
              </div>
              <div class="db_info_table_row">
                  <div class="db_tools_table_cell_a" >
                      <button type="button" class="btn btn-default pa-btn pa-btn-delete bg-red dbtools-button" id="btnUnlockFields" onclick="askUnlockFields()"><?= lang('Maintenance_Tool_UnlockFields');?></button>
                  </div>
                  <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_UnlockFields_text');?></div>
              </div>
              <div class="db_info_table_row">
                  <div class="db_tools_table_cell_a" >
                      <button type="button" class="btn btn-default pa-btn pa-btn-delete bg-red dbtools-button" id="btnDeleteActHistory" onclick="askDeleteActHistory()"><?= lang('Maintenance_Tool_del_ActHistory');?></button>
                  </div>
                  <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_del_ActHistory_text');?></div>
              </div>
              <div class="db_info_table_row">
                  <div class="db_tools_table_cell_a" >
                      <button type="button" class="btn btn-default pa-btn pa-btn-delete bg-red dbtools-button" id="btnRestartServer" onclick="askRestartBackend()"><?= lang('Maint_RestartServer');?></button>
                  </div>
                  <div class="db_tools_table_cell_b"><?= lang('Maint_Restart_Server_noti_text');?></div>
              </div>
          </div>
        </div>

        <!-- ---------------------------Backup restore -------------------------------------------- -->
        <div class="tab-pane" id="tab_BackupRestore">
          <?php require 'php/templates/skel_tab_maint_backup.php'; ?>
          <div class="db_info_table">
            <div class="db_info_table_row">
              <div class="db_tools_table_cell_a" >
                  <button type="button" class="btn btn-default pa-btn bg-green dbtools-button" id="btnExportCSV" onclick="ExportCSV()"><?= lang('Maintenance_Tool_ExportCSV');?></button>
              </div>
              <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_ExportCSV_text');?></div>
            </div>
            <div class="db_info_table_row">
                <div class="db_tools_table_cell_a" >
                    <button type="button" class="btn btn-default pa-btn pa-btn-delete bg-red dbtools-button" id="btnImportCSV" onclick="askImportCSV()"><?= lang('Maintenance_Tool_ImportCSV');?></button>
                </div>
                <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_ImportCSV_text');?></div>
            </div>
            <div class="db_info_table_row">
                <div class="db_tools_table_cell_a" >
                    <button type="button" class="btn btn-default pa-btn pa-btn-delete bg-red dbtools-button" id="btnImportPastedCSV" onclick="askImportPastedCSV()"><?= lang('Maintenance_Tool_ImportPastedCSV');?></button>
                </div>
                <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_ImportPastedCSV_text');?></div>
            </div>
            <div class="db_info_table_row">
              <div class="db_tools_table_cell_a" >
                  <button type="button" class="btn btn-default pa-btn bg-green dbtools-button" id="btnDownloadConfig" onclick="DownloadConfig()"><?= lang('Maintenance_Tool_DownloadConfig');?></button>
              </div>
              <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_DownloadConfig_text');?></div>
            </div>
            <div class="db_info_table_row">
                <div class="db_tools_table_cell_a" >
                    <button type="button" class="btn btn-default pa-btn pa-btn-delete bg-red dbtools-button" id="btnImportPastedConfig" onclick="askImportPastedConfig()"><?= lang('Maintenance_Tool_ImportPastedConfig');?></button>
                </div>
                <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_ImportPastedConfig_text');?></div>
            </div>
            <div class="db_info_table_row">
              <div class="db_tools_table_cell_a" >
                  <button type="button" class="btn btn-default pa-btn bg-green dbtools-button" id="btnDownloadWorkflows" onclick="DownloadWorkflows()"><?= lang('Maintenance_Tool_DownloadWorkflows');?></button>
              </div>
              <div class="db_tools_table_cell_b"><?= lang('Maintenance_Tool_DownloadWorkflows_text');?></div>
            </div>
          </div>
        </div>
        <!-- ---------------------------Logging-------------------------------------------- -->
        <div class="tab-pane" id="tab_Logging">
          <?php require 'php/templates/skel_tab_maint_logging.php'; ?>
          <div class="container">
            <div class="row actions">
              <div class="col-sm-2">
                <div class="form-check toggle">
                  <label class="form-check-label pointer" for="logsAutoRefresh">
                    <input class="form-check-input" type="checkbox" id="logsAutoRefresh" onchange="toggleAutoRefresh()" />
                    Auto-refresh
                  </label>
                </div>
              </div>
              <div class="col-sm-2">
                <div class="form-check  toggle">
                  <label class="form-check-label pointer" for="logsAutoScroll">
                    <input class="form-check-input" type="checkbox" checked id="logsAutoScroll" />
                    Auto-scroll
                  </label>
                </div>
              </div>
              <div class="col-sm-8">
                <div class="form-inline toggle">
                  <input class="form-control" type="text" id="logsFilter" oninput="applyFilter()" placeholder="Filter lines with text..." />
                </div>
              </div>
            </div>
          </div>
          <div class="db_info_table">
            <div id="logsPlc"></div>
          </div>
        </div>

        <!-- ---------------------------Bulk edit -------------------------------------------- -->
        <div class="tab-pane" id="tab_multiEdit">
            <?php require 'php/templates/skel_tab_maint_multiedit.php'; ?>
            <div class="db_info_table">
                <div class="box box-solid">
                    <?php
                      require 'multiEditCore.php';
                    ?>

                </div>
            </div>
        </div>

        <!-- ------------------------------------------------------------------------------ -->

      </div>
      </div>

      <div class="box-body " style="text-align: center;">
        <h5 class="text-aqua" style="font-size: 16px;">
          <span id="lastCommit">

          </span>
          <span id="lastDockerUpdate">

          </span>
        </h5>
      </div>


    </div>



  </section>



  <!-- /.content -->
  <?php
    require 'php/templates/footer.php';
  ?>
</div>
<!-- /.content-wrapper -->

<!-- ----------------------------------------------------------------------- -->



<script>

var emptyArr = ['undefined', "", undefined, null];
var selectedTab                 = 'tab_DBTools_id';

// initializeTabs() is called in window.onload

// -----------------------------------------------------------
// delete devices with emty macs
function askDeleteDevicesWithEmptyMACs () {
  // Ask
  showModalWarning('<?= lang('Maintenance_Tool_del_empty_macs_noti');?>', '<?= lang('Maintenance_Tool_del_empty_macs_noti_text');?>',
    'Cancel', 'Delete', 'deleteDevicesWithEmptyMACs');
}
// -----------------------------------------------------------
function deleteDevicesWithEmptyMACs()
{
  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");
  const url = `${apiBase}/devices/empty-macs`;

  $.ajax({
    url,
    method: "DELETE",
    headers: { "Authorization": `Bearer ${apiToken}` },
    success: function(response) {
      showMessage(response.success ? "Devices deleted successfully" : (response.error || "Unknown error"));
      write_notification(`[Maintenance] All devices without a Mac manually deleted`, 'info');
    },
    error: function(xhr, status, error) {
      console.error("Error deleting devices:", status, error);
      showMessage("Error: " + (xhr.responseJSON?.error || error));
    }
  });
}

// -----------------------------------------------------------
// delete all devices
function askDeleteAllDevices () {
  // Ask
  showModalWarning('<?= lang('Maintenance_Tool_del_alldev_noti');?>', '<?= lang('Maintenance_Tool_del_alldev_noti_text');?>',
    '<?= lang('Gen_Cancel');?>', '<?= lang('Gen_Delete');?>', 'deleteAllDevices');
}
// -----------------------------------------------------------
function deleteAllDevices()
{
  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");
  const url = `${apiBase}/devices`;

  $.ajax({
    url,
    method: "DELETE",
    headers: { "Authorization": `Bearer ${apiToken}` },
    data: JSON.stringify({
      macs: [],
    confirm_delete_all: true
    }),
    contentType: "application/json",
    success: function(response) {
      showMessage(response.success ? "All devices deleted successfully" : (response.error || "Unknown error"));
      write_notification(`[Maintenance] All devices manually deleted`, 'info');
    },
    error: function(xhr, status, error) {
      console.error("Error deleting devices:", status, error);
      showMessage("Error: " + (xhr.responseJSON?.error || error));
    }
  });
}

// -----------------------------------------------------------
// delete all (unknown) devices
function askDeleteUnknown () {
  // Ask
  showModalWarning('<?= lang('Maintenance_Tool_del_unknowndev_noti');?>', '<?= lang('Maintenance_Tool_del_unknowndev_noti_text');?>',
    '<?= lang('Gen_Cancel');?>', '<?= lang('Gen_Delete');?>', 'deleteUnknownDevices');
}
// -----------------------------------------------------------
function deleteUnknownDevices()
{
  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");
  const url = `${apiBase}/devices/unknown`;

  $.ajax({
    url,
    method: "DELETE",
    headers: { "Authorization": `Bearer ${apiToken}` },
    success: function(response) {
      showMessage(response.success ? "Unknown devices deleted successfully" : (response.error || "Unknown error"));
      write_notification(`[Maintenance] Unknown devices manually deleted`, 'info');
    },
    error: function(xhr, status, error) {
      console.error("Error deleting unknown devices:", status, error);
      showMessage("Error: " + (xhr.responseJSON?.error || error));
    }
  });
}

// -----------------------------------------------------------
// delete all Events
function askDeleteEvents () {
  // Ask
  showModalWarning('<?= lang('Maintenance_Tool_del_allevents_noti');?>', '<?= lang('Maintenance_Tool_del_allevents_noti_text');?>',
    '<?= lang('Gen_Cancel');?>', '<?= lang('Gen_Delete');?>', 'deleteEvents');
}
// -----------------------------------------------------------
function deleteEvents()
{
  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");
  const url = `${apiBase}/events`;

  $.ajax({
    url,
    method: "DELETE",
    headers: { "Authorization": `Bearer ${apiToken}` },
    success: function(response) {
      showMessage(response.success ? "All events deleted successfully" : (response.error || "Unknown error"));
      write_notification(`[Maintenance] Events manually deleted (all)`, 'info');
    },
    error: function(xhr, status, error) {
      console.error("Error deleting events:", status, error);
      showMessage("Error: " + (xhr.responseJSON?.error || error));
    }
  });
}

// -----------------------------------------------------------
// delete all Events older than 30 days
function askDeleteEvents30 () {
  // Ask
  showModalWarning('<?= lang('Maintenance_Tool_del_allevents30_noti');?>', '<?= lang('Maintenance_Tool_del_allevents30_noti_text');?>',
    '<?= lang('Gen_Cancel');?>', '<?= lang('Gen_Delete');?>', 'deleteEvents30');
}
// -----------------------------------------------------------
function deleteEvents30()
{
  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");
  const url = `${apiBase}/events/30`;

  $.ajax({
    url,
    method: "DELETE",
    headers: { "Authorization": `Bearer ${apiToken}` },
    success: function(response) {
      showMessage(response.success ? "Events older than 30 days deleted successfully" : (response.error || "Unknown error"));
      write_notification(`[Maintenance] Events manually deleted (last 30 days kept)`, 'info');
    },
    error: function(xhr, status, error) {
      console.error("Error deleting events:", status, error);
      showMessage("Error: " + (xhr.responseJSON?.error || error));
    }
  });
}

// -----------------------------------------------------------
// Unlock/clear sources
function askUnlockFields () {
  // Ask
  showModalWarning('<?= lang('Maintenance_Tool_UnlockFields_noti');?>', '<?= lang('Maintenance_Tool_UnlockFields_noti_text');?>',
    '<?= lang('Gen_Cancel');?>', '<?= lang('Gen_Delete');?>', () => unlockFields(true));
}
function unlockFields(clearAllFields) {


  console.log("clearAllFields");
  console.log(clearAllFields);

  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");
  const url = `${apiBase}/devices/fields/unlock`;

  // Payload: clear all sources for all devices and all fields
  const payload = {
    mac: null,        // null = all devices
    fields: null,     // null = all tracked fields
    clearAll: clearAllFields    // clear all source values
  };

  $.ajax({
    url: url,
    method: "POST",
    contentType: "application/json",
    headers: {
      "Authorization": `Bearer ${apiToken}`
    },
    data: JSON.stringify(payload),
    success: function(response) {
      showMessage(response.success
        ? "All device fields unlocked/cleared successfully"
        : (response.error || "Unknown error")
      );
    },
    error: function(xhr, status, error) {
      console.error("Error unlocking fields:", status, error);
      showMessage("Error: " + (xhr.responseJSON?.error || error));
    }
  });
}

// -----------------------------------------------------------
// delete History
function askDeleteActHistory () {
  // Ask
  showModalWarning('<?= lang('Maintenance_Tool_del_ActHistory_noti');?>', '<?= lang('Maintenance_Tool_del_ActHistory_noti_text');?>',
    '<?= lang('Gen_Cancel');?>', '<?= lang('Gen_Delete');?>', 'deleteActHistory');
}
function deleteActHistory()
{
  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");
  const url = `${apiBase}/history`;

  $.ajax({
    url,
    method: "DELETE",
    headers: { "Authorization": `Bearer ${apiToken}` },
    success: function(response) {
      showMessage(response.success ? "History deleted successfully" : (response.error || "Unknown error"));
    },
    error: function(xhr, status, error) {
      console.error("Error deleting history:", status, error);
      showMessage("Error: " + (xhr.responseJSON?.error || error));
    }
  });
}

// -----------------------------------------------------------
// Import pasted Config ASK
function askImportPastedConfig() {

  // Add new icon as base64 string
  showModalInput ('<i class="fa fa-square-plus pointer"></i> <?= lang('Maintenance_Tool_ImportConfig_noti');?>', '<?= lang('Maintenance_Tool_ImportPastedConfig_noti_text');?>',
    '<?= lang('Gen_Cancel');?>', '<?= lang('Gen_Okay');?>', 'UploadConfig');
}

// -----------------------------------------------------------
// Upload Settings Config
function UploadConfig()
{
  const appConf = $('#modal-input-textarea').val();
  const appConfBase64 = utf8ToBase64(appConf);

  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");
  const url = `${apiBase}/config/app-conf/import`;

  $.ajax({
    url,
    method: "POST",
    headers: { "Authorization": `Bearer ${apiToken}` },
    data: JSON.stringify({ content: appConfBase64 }),
    contentType: "application/json",
    success: function(response) {
      // Escaped defensively before reaching write_notification() (the
      // Notifications page renders stored content via innerHTML) - today's
      // restore_app_conf() error text only ever reflects a constrained,
      // alphanumeric setting key, never raw value content, but the same
      // escaping workflowsCore.php's saveWorkflows() needs for its own
      // (currently unconstrained) reflected content costs nothing here.
      write_notification(response.success ? `[Maintenance] Configuration restored successfully` : `[Important] ${escapeHtml(response.error || "Unknown error")}`, response.success ? 'info' : 'interrupt');
    },
    error: function(xhr, status, error) {
      console.error("Error restoring configuration:", status, error);
      write_notification(`[Important] Error: ${escapeHtml(xhr.responseJSON?.error || error)}`, 'interrupt');
    }
  });
}

// -----------------------------------------------------------
// Download a file from an authenticated REST route via Bearer token -
// openInNewTab() can't attach an Authorization header to a plain
// navigation, so this fetches the content itself and triggers a synthetic
// download, the same pattern ExportCSV() above already uses. A query-string
// token isn't an option here: is_authorized() (api_server_start.py) only
// trusts the Authorization header on general routes, by design (a
// query-string token is far more likely to end up in access logs, browser
// history, or a Referer header).
function downloadFromApi(path, downloadFilename)
{
  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");

  fetch(`${apiBase}${path}`, {
    method: 'GET',
    headers: { 'Authorization': `Bearer ${apiToken}` }
  })
  .then(response => {
    if (!response.ok) {
      return response.json().then(err => {
        throw new Error(err.error || 'Download failed');
      });
    }
    return response.blob();
  })
  .then(blob => {
    const downloadUrl = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.style.display = 'none';
    a.href = downloadUrl;
    a.download = downloadFilename;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => {
      window.URL.revokeObjectURL(downloadUrl);
      document.body.removeChild(a);
    }, 100);
  })
  .catch(error => {
    console.error('Download error:', error);
    showMessage('Error: ' + error.message);
  });
}

// -----------------------------------------------------------
// Download Settings Config
function DownloadConfig()
{
  downloadFromApi('/config/app-conf/export', 'app.conf');
}

// -----------------------------------------------------------
// Download Workflows

function DownloadWorkflows()
{
  downloadFromApi('/config/workflows/export', 'workflows.json');
}



// -----------------------------------------------------------
// Export CSV
function ExportCSV()
{
  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");
  const url = `${apiBase}/devices/export/csv`;

  fetch(url, {
    method: 'GET',
    headers: {
      'Authorization': `Bearer ${apiToken}`
    }
  })
  .then(response => {
    if (!response.ok) {
      return response.json().then(err => {
        throw new Error(err.error || 'Export failed');
      });
    }
    return response.blob();
  })
  .then(blob => {
    const downloadUrl = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.style.display = 'none';
    a.href = downloadUrl;
    a.download = 'devices.csv';
    document.body.appendChild(a);

    // Trigger download
    a.click();

    // Cleanup after a short delay
    setTimeout(() => {
      window.URL.revokeObjectURL(downloadUrl);
      document.body.removeChild(a);
    }, 100);

    showMessage('Export completed successfully');
  })
  .catch(error => {
    console.error('Export error:', error);
    showMessage('Error: ' + error.message);
  });
}

// -----------------------------------------------------------
// Import CSV
function askImportCSV() {
  // Ask
  showModalWarning('<?= lang('Maintenance_Tool_ImportCSV_noti');?>', '<?= lang('Maintenance_Tool_ImportCSV_noti_text');?>',
    '<?= lang('Gen_Cancel');?>', '<?= lang('Gen_Okay');?>', 'ImportCSV');
}
function ImportCSV()
{
  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");
  const url = `${apiBase}/devices/import`;

  $.ajax({
    url,
    method: "POST",
    headers: { "Authorization": `Bearer ${apiToken}` },
    success: function(response) {
      showMessage(response.success ? (response.message || "Devices imported successfully") : (response.error || "Unknown error"));
      write_notification(`[Maintenance] Devices imported from CSV file`, 'info');
    },
    error: function(xhr, status, error) {
      console.error("Error importing devices:", status, error);
      showMessage("Error: " + (xhr.responseJSON?.error || error));
    }
  });
}

// -----------------------------------------------------------
// Import pasted CSV
function askImportPastedCSV() {

  // Add new icon as base64 string
  showModalInput ('<i class="fa fa-square-plus pointer"></i> <?= lang('Maintenance_Tool_ImportCSV_noti');?>', '<?= lang('Maintenance_Tool_ImportPastedCSV_noti_text');?>',
    '<?= lang('Gen_Cancel');?>', '<?= lang('Gen_Okay');?>', 'ImportPastedCSV');
}

function ImportPastedCSV()
{
  var csv = $('#modal-input-textarea').val();
  console.log(csv);

  csvBase64 = utf8ToBase64(csv);
  console.log(csvBase64);

  const apiBase = getApiBase();
  const apiToken = getSetting("API_TOKEN");
  const url = `${apiBase}/devices/import`;

  $.ajax({
    url,
    method: "POST",
    headers: { "Authorization": `Bearer ${apiToken}` },
    data: JSON.stringify({ content: csvBase64 }),
    contentType: "application/json",
    success: function(response) {

      console.log(response);

      showMessage(response.success ? (response.message ||  response.inserted + " Devices imported successfully") : (response.error || "Unknown error"));
      write_notification(`[Maintenance] Devices imported from pasted content`, 'info');
    },
    error: function(xhr, status, error) {
      console.error("Error importing devices:", status, error);
      showMessage("Error: " + (xhr.responseJSON?.error || error));
    }
  });
}


// --------------------------------------------------------

// Clean log file
var targetLogFile = "";
var logFileAction = "";


// --------------------------------------------------------

function logManage(callback) {
  targetLogFile = arguments[0];  // target
  logFileAction = arguments[1];  // action
  // Ask
  showModalWarning('<?= lang('Gen_Purge');?>' + ' ' + arguments[1], '<?= lang('Gen_AreYouSure');?>',
    '<?= lang('Gen_Cancel');?>', '<?= lang('Gen_Okay');?>', "performLogManage");
}

// --------------------------------------------------------
function performLogManage() {
  // Execute
  console.log("targetLogFile:" + targetLogFile)
  console.log("logFileAction:" + logFileAction)

  // Get API token and base URL
  const apiToken = getSetting("API_TOKEN");
  const apiBaseUrl = getApiBase();
  const url = `${apiBaseUrl}/logs?file=${encodeURIComponent(targetLogFile)}`;

  $.ajax({
    method: "DELETE",
    url: url,
    headers: {
      "Authorization": "Bearer " + apiToken,
      "Content-Type": "application/json"
    },
    success: function(data, textStatus) {
        showModalOk('Result', data.message || 'Log file purged successfully');
        write_notification(`[Maintenance] Log file "${targetLogFile}" manually purged`, 'info')
    },
    error: function(xhr, status, error) {
      console.error("Error purging log file:", status, error);
      showModalOk('Error', xhr.responseJSON?.error || error);
    }
  })
}

// --------------------------------------------------------
// scroll down the log areas
function scrollDown() {

    var elementToCheck = $("#tab_Logging_id");

    // Check if the parent <li> is active
    if (elementToCheck.parent().hasClass("active")) {
      var textAreas = $("#logsPlc textarea");

      textAreas.each(function() {
        $(this).scrollTop(this.scrollHeight);
      });
    }

}


// --------------------------------------------------------
// General initialization
// --------------------------------------------------------
function initializeTabs() {
  initializeTabsShared({
    cacheKey:    'activeMaintenanceTab',
    defaultTab:  'tab_DBTools_id',
    useHash:     true,
    idSuffix:    '_id',
    delay:       50
  });
  setTimeout(() => {
    hideSpinner();
  }, 50);
}

//------------------------------------------------------------------------------
//  Logs render functionality
//------------------------------------------------------------------------------

//------------------------------------------------------------------------------
// Manages the auto-refresh functionality for the logs
let intervalId;

function toggleAutoRefresh() {
  const checkbox = $('#logsAutoRefresh')[0];

  if (checkbox.checked) {
    intervalId = setInterval(renderLogs, 1000);
  } else {
    clearInterval(intervalId);
  }
}

//------------------------------------------------------------------------------
// Manages the filter application on the logs
function applyFilter() {
      const filterText = $("#logsFilter").val().toLowerCase();

      $(".logs").each(function() {
        const originalText = $(this).data('originalText') || $(this).val();

        if (!$(this).data('originalText')) {
          $(this).data('originalText', originalText);
        }

        const filteredLines = originalText.split('\n').filter(line =>
          line.toLowerCase().includes(filterText)
        );

        $(this).val(filteredLines.join('\n'));
      });
    }

//------------------------------------------------------------------------------
// Renders all the logs
function renderLogs(customData) {
    $.ajax({
      url: 'php/components/logs.php', // PHP script URL
      type: 'POST', // Use POST method to send data
      dataType: 'html', // Expect HTML response
      // data: { items: JSON.stringify(customData) }, // Send customData as JSON
      success: function(response) {
        $('#logsPlc').html(response); // Replace container content with fetched HTML
        hideMaintLoggingSkeleton();

        applyFilter();

        if($('#logsAutoScroll')[0].checked)
        {
          scrollDown(); // scroll down the logs
        }

      },
      error: function(xhr, status, error) {
        console.error('Error fetching infoboxes:', error);
        hideMaintLoggingSkeleton();
      }
    });
  }

//------------------------------------------------------------------------------
// Init
window.onload = function asyncFooter() {
  renderLogs();

  initializeTabs();

  try {
    $("#lastCommit").append('<a href="https://github.com/netalertx/NetAlertX/commits" target="_blank"><img alt="GitHub last commit" src="https://img.shields.io/github/last-commit/jokob-sk/netalertx/main?logo=github"></a>');

    $("#lastDockerUpdate").append(
      '<a href="https://github.com/netalertx/NetAlertX/releases" target="_blank"><img alt="Docker last pushed" src="https://img.shields.io/github/v/release/jokob-sk/NetAlertX?color=0aa8d2&logoColor=fff&logo=GitHub&label=Latest"></a>');
  } catch (error) {
    console.error('Failed to load GitHub badges:', error);
  }
};

</script>

<script>
  function hideMaintDBToolsSkeleton()   { $('#skel-tab-maint-dbtools').fadeOut(0, function() { $(this).remove(); }); }
  function hideMaintBackupSkeleton()    { $('#skel-tab-maint-backup').fadeOut(0, function() { $(this).remove(); }); }
  function hideMaintLoggingSkeleton()   { $('#skel-tab-maint-logging').fadeOut(0, function() { $(this).remove(); }); }
  function hideMaintMultiEditSkeleton() { $('#skel-tab-maint-multiedit').fadeOut(0, function() { $(this).remove(); }); }

  // Static tabs: content is PHP-rendered — dismiss immediately, no waiting for onload
  hideMaintDBToolsSkeleton();
  hideMaintBackupSkeleton();
  hideMaintMultiEditSkeleton();

  // Logging tab: AJAX-driven — fallback timeout only
  window.addEventListener('load', function() {
    setTimeout(hideMaintLoggingSkeleton, 15000);
  });
</script>

<script>
  hideSpinner();
</script>


