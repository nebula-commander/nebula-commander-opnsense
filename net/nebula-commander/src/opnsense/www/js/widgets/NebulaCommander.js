/*
 * Nebula Commander OPNsense plugin (os-nebula-commander)
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

export default class NebulaCommander extends BaseTableWidget {
    constructor() {
        super();
        this.tickTimeout = 30;
    }

    getMarkup() {
        const $container = $('<div></div>');
        $container.append(this.createTable('nebulacommanderTable', {headerPosition: 'left'}));
        return $container;
    }

    async onWidgetTick() {
        const data = await this.ajaxCall('/api/nebulacommander/status/get');
        if (!data || data.status !== 'ok') {
            this.displayMessage(this.translations.noData);
            return;
        }
        if (!data.running) {
            this.displayMessage(this.translations.stopped);
            return;
        }
        if (!data.networks.length) {
            this.displayMessage(this.translations.notEnrolled);
            return;
        }
        const json = JSON.stringify(data.networks);
        if (json === this.lastJson) {
            return;
        }
        this.lastJson = json;
        const esc = (v) => $('<div/>').text(v === null || v === undefined ? '' : String(v)).html();
        const rows = data.networks.map((net) => {
            const state = (net.status || {}).state || 'unknown';
            const color = state === 'connected' ? 'text-success' : (state === 'error' ? 'text-danger' : 'text-warning');
            const roles = [];
            if (((net.routing || {}).routes || []).length) {
                roles.push(`${this.translations.router}: ${net.routing.routes.map(esc).join(', ')}`);
            }
            if ((net.routing || {}).exit_node) {
                roles.push(this.translations.exitNode);
            }
            return [
                `<div><i class="fa fa-circle ${color}"></i> ${esc(net.name || net.id)}</div>`,
                `<div>${esc(net.overlay_ip || '-')}${roles.length ? '<br/>' + roles.join('<br/>') : ''}</div>`,
            ];
        });
        super.updateTable('nebulacommanderTable', rows);
    }

    displayMessage(message) {
        this.lastJson = null;
        $('#nebulacommanderTable').empty().append($('<div class="error-message"></div>').text(message));
    }
}
