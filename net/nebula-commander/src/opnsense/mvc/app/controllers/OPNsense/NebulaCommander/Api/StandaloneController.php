<?php

/*
 * Nebula Commander OPNsense plugin (os-nebula-commander)
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

namespace OPNsense\NebulaCommander\Api;

use OPNsense\Base\ApiControllerBase;

/**
 * Standalone Nebula networks: plain Nebula configs, no Nebula Commander server.
 * Validation (YAML, certificates, `nebula -test`) happens in ncctl.py as root.
 */
class StandaloneController extends ApiControllerBase
{
    use NcctlTrait;

    private const MAX_FIELD = 262144;

    public function listAction()
    {
        return $this->ncctl('standalone_list');
    }

    public function saveAction()
    {
        if (!$this->request->isPost()) {
            return ['status' => 'error', 'message' => 'POST required'];
        }
        $payload = [];
        foreach (['id', 'name', 'config', 'ca', 'cert', 'key', 'form'] as $field) {
            $value = (string)$this->request->getPost($field);
            if (strlen($value) > self::MAX_FIELD) {
                return ['status' => 'error', 'message' => gettext('The config is too large.')];
            }
            $payload[$field] = $value;
        }
        if ($payload['id'] !== '' && !preg_match('/^[0-9a-f]{8}$/', $payload['id'])) {
            return ['status' => 'error', 'message' => gettext('Which standalone network?')];
        }
        // The payload carries a private key: hand it to configd in a private file, never on
        // a command line (which other processes and the configd log could see).
        $path = tempnam('/tmp', 'ncsa-');
        if ($path === false) {
            return ['status' => 'error', 'message' => gettext('Could not write a temporary file.')];
        }
        try {
            chmod($path, 0600);
            if (file_put_contents($path, json_encode($payload)) === false) {
                return ['status' => 'error', 'message' => gettext('Could not write a temporary file.')];
            }
            return $this->ncctl('standalone_save', [$path]);
        } finally {
            @unlink($path);
        }
    }

    public function removeAction($id = null)
    {
        if (!$this->request->isPost() || !preg_match('/^[0-9a-f]{8}$/', (string)$id)) {
            return ['status' => 'error', 'message' => gettext('Which standalone network?')];
        }
        return $this->ncctl('standalone_remove', [$id]);
    }

    public function enableAction($id = null, $enabled = null)
    {
        if (!$this->request->isPost() || !preg_match('/^[0-9a-f]{8}$/', (string)$id) ||
            !in_array((string)$enabled, ['0', '1'], true)) {
            return ['status' => 'error', 'message' => gettext('Which standalone network?')];
        }
        return $this->ncctl('standalone_enable', [$id, $enabled]);
    }
}
