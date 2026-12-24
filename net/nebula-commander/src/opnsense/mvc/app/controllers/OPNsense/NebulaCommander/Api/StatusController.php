<?php

/*
 * Nebula Commander OPNsense plugin (os-nebula-commander)
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

namespace OPNsense\NebulaCommander\Api;

use OPNsense\Base\ApiControllerBase;

class StatusController extends ApiControllerBase
{
    use NcctlTrait;

    public function getAction()
    {
        return $this->ncctl('info');
    }
}
