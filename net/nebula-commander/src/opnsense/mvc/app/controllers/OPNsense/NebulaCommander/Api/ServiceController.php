<?php

/*
 * Nebula Commander OPNsense plugin (os-nebula-commander)
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

namespace OPNsense\NebulaCommander\Api;

use OPNsense\Base\ApiMutableServiceControllerBase;

class ServiceController extends ApiMutableServiceControllerBase
{
    protected static $internalServiceClass = '\OPNsense\NebulaCommander\General';
    protected static $internalServiceEnabled = 'enabled';
    protected static $internalServiceTemplate = 'OPNsense/NebulaCommander';
    protected static $internalServiceName = 'nebulacommander';

    /* The "Nebula" interface group and the automatic rules follow the enabled and
     * automatic-rules settings. */
    protected function invokeInterfaceRegistration()
    {
        return true;
    }

    protected function invokeFirewallReload()
    {
        return true;
    }
}
