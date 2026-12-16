//--------------------------------------------------------------
/**
 * Shows or hides the new-version / up-to-date / check-disabled notifications
 * based on the cached isNewVersion and checkVersionEnabled cookies.
 */
function versionUpdateUI(){

  isNewVersion = getCookie("isNewVersion")
  checkVersionEnabled = getCookie("checkVersionEnabled")

  // console.log(isNewVersion)

  // CHECK_VERSION disabled: we genuinely don't know if a new version exists,
  // so don't show the "up-to-date" message - that would be incorrect, not just stale.
  if(checkVersionEnabled == "false")
  {
    console.log("Version check disabled")

    maintenanceDiv = $('#version-check-disabled-text')
  }
  // if the release_timestamp is older by 10 min or more as the build timestamp then there is a new release available
  else if(isNewVersion != "false")
  {
    console.log("New release!")
    // handling the navigation menu icon
    $('#version').attr("class", $('#version').attr("class").replace("myhidden", ""))

    maintenanceDiv = $('#new-version-text')
  }
  else{
    console.log("All up-to-date!")

    maintenanceDiv = $('#current-version-text')
  }

  // handling the maintenance section message
  if(emptyArr.includes(maintenanceDiv) == false && $(maintenanceDiv).length != 0)
  {
    $(maintenanceDiv).attr("class", $(maintenanceDiv).attr("class").replace("myhidden", ""))
  }

  updateNavPendingDot();

}

//--------------------------------------------------------------
/**
 * Checks if a new version is available via the global app_state.json and
 * caches the result (plus whether automatic version checks are enabled)
 * in cookies for versionUpdateUI() to read.
 */
function checkIfNewVersionAvailable()
{
  $.get('php/server/query_json.php', { file: 'app_state.json', nocache: Date.now() }, function(appState) {

    // console.log(appState["isNewVersionChecked"])
    // console.log(appState["isNewVersion"])

    // cache value
    setCookie("isNewVersion", appState["isNewVersion"], 30);
    setCookie("isNewVersionChecked", appState["isNewVersionChecked"], 30);
    setCookie("checkVersionEnabled", appState["checkVersionEnabled"], 30);

    versionUpdateUI();

  })
}

// handle the dispaly of the NEW icon
checkIfNewVersionAvailable()
