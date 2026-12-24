<?php

/*
 * Nebula Commander OPNsense plugin (os-nebula-commander)
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

namespace OPNsense\NebulaCommander\Api;

use OPNsense\Base\ApiMutableModelControllerBase;

class GeneralController extends ApiMutableModelControllerBase
{
    protected static $internalModelName = 'general';
    protected static $internalModelClass = '\OPNsense\NebulaCommander\General';
}
