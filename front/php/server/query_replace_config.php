<?php

// ---- IMPORTS ----
//------------------------------------------------------------------------------
// Check if authenticated
require_once $_SERVER['DOCUMENT_ROOT'] . '/php/templates/security.php';

// Get init.php
require dirname(__FILE__) . '/../server/init.php';
// ---- IMPORTS ----

header('Content-Type: text/plain; charset=utf-8');

global $configFolderPath;

//------------------------------------------------------------------------------
// Handle incoming requests
if ($_SERVER['REQUEST_METHOD'] === 'POST') {

    requireCsrfToken();

    $base64Data = $_POST['base64data'] ?? null;
    if (!$base64Data) {
        http_response_code(400);
        die("Missing 'base64data' parameter.");
    }

    $fileName = $_POST['fileName'] ?? null;
    if (!$fileName) {
        http_response_code(400);
        die("Missing 'fileName' parameter.");
    }

    //--------------------------------------------------------------------------
    // All three filenames this endpoint used to accept now have their own
    // validated, Python-native restore path - app.conf and workflows.json
    // via /config/app-conf/import and /config/workflows/import (which check
    // every line/entry's content against the registered settings schema or
    // each workflow's own trigger tokens before writing anything, unlike
    // this endpoint's filename-only check), and devices.csv via the
    // pre-existing /devices/import. Left empty, not deleted outright - this
    // endpoint now unconditionally rejects every request via the existing
    // "Invalid fileName." response below, closing it as a bypass of those
    // new validation paths without removing the file itself - that broader
    // sweep needs its own grep confirming nothing else still references
    // this file, not done piecemeal here.
    $safeName = basename($fileName);

    $allowedFiles = [];

    if (!in_array($safeName, $allowedFiles, true)) {
        http_response_code(400);
        die("Invalid fileName.");
    }

    $fullPath = rtrim($configFolderPath, DIRECTORY_SEPARATOR)
        . DIRECTORY_SEPARATOR
        . $safeName;

    //--------------------------------------------------------------------------
    // Decode incoming base64 data
    $input = base64_decode($base64Data, true);

    if ($input === false) {
        http_response_code(400);
        die("Invalid base64 data.");
    }

    //--------------------------------------------------------------------------
    // Backup the original file
    if (file_exists($fullPath)) {
        copy($fullPath, $fullPath . ".bak");
    }

    //--------------------------------------------------------------------------
    // Write the new configuration
    if (file_put_contents($fullPath, $input, LOCK_EX) === false) {
        http_response_code(500);
        die("Unable to save configuration file.");
    }

    echo "Configuration file saved successfully: " . $safeName;
}