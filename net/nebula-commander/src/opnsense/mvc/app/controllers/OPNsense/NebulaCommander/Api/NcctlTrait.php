<?php

/*
 * Nebula Commander OPNsense plugin (os-nebula-commander)
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

namespace OPNsense\NebulaCommander\Api;

use OPNsense\Core\Backend;

/**
 * Runs an ncctl.py command through configd and decodes its JSON answer.
 */
trait NcctlTrait
{
    protected function ncctl($action, $params = [], $timeout = 120)
    {
        $out = (new Backend())->configdpRun('nebulacommander ' . $action, $params, false, $timeout);
        $data = json_decode(trim((string)$out), true);
        if (!is_array($data)) {
            return ['status' => 'error', 'message' => gettext('No answer from the Nebula Commander backend.')];
        }
        return $data;
    }
}
