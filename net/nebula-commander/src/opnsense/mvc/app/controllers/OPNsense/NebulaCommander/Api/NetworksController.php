<?php

/*
 * Nebula Commander OPNsense plugin (os-nebula-commander)
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

namespace OPNsense\NebulaCommander\Api;

use OPNsense\Base\ApiControllerBase;

class NetworksController extends ApiControllerBase
{
    use NcctlTrait;

    public function listAction()
    {
        return $this->ncctl('networks');
    }

    public function enrollAction()
    {
        if (!$this->request->isPost()) {
            return ['status' => 'error', 'message' => 'POST required'];
        }
        $server = trim((string)$this->request->getPost('server'));
        $code = trim((string)$this->request->getPost('code'));
        if ($server === '' || $code === '') {
            return ['status' => 'error', 'message' => gettext('Enter the server URL and the enrollment code.')];
        }
        return $this->ncctl('enroll', [$server, $code]);
    }

    public function removeAction($id = null)
    {
        if (!$this->request->isPost() || !preg_match('/^[A-Za-z0-9_-]{1,64}$/', (string)$id)) {
            return ['status' => 'error', 'message' => gettext('Which network?')];
        }
        return $this->ncctl('remove', [$id]);
    }

    public function pollAction()
    {
        if (!$this->request->isPost()) {
            return ['status' => 'error', 'message' => 'POST required'];
        }
        return $this->ncctl('poll');
    }
}
