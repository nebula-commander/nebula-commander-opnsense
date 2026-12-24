<?php

/*
 * Nebula Commander OPNsense plugin (os-nebula-commander)
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

namespace OPNsense\NebulaCommander\Api;

use OPNsense\Base\ApiControllerBase;

class RoutesController extends ApiControllerBase
{
    use NcctlTrait;

    public function listAction()
    {
        return $this->ncctl('routes', ['']);
    }

    private function routeParams()
    {
        $network = trim((string)$this->request->getPost('network'));
        $route = trim((string)$this->request->getPost('route'));
        $via = trim((string)$this->request->getPost('via'));
        if (!preg_match('/^[A-Za-z0-9_-]{1,64}$/', $network) || !preg_match('#^[0-9a-fA-F:.]+/[0-9]{1,3}$#', $route)) {
            return null;
        }
        if ($via !== '' && !preg_match('/^[0-9a-fA-F:.]+$/', $via)) {
            return null;
        }
        return [$network, $route, $via];
    }

    public function acceptAction()
    {
        $p = $this->request->isPost() ? $this->routeParams() : null;
        if ($p === null) {
            return ['status' => 'error', 'message' => gettext('Invalid route.')];
        }
        return $this->ncctl('accept', $p);
    }

    public function rejectAction()
    {
        $p = $this->request->isPost() ? $this->routeParams() : null;
        if ($p === null) {
            return ['status' => 'error', 'message' => gettext('Invalid route.')];
        }
        return $this->ncctl('reject', [$p[0], $p[1]]);
    }
}
