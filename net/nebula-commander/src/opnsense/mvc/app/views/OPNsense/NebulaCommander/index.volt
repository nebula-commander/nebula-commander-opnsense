{#
 # Nebula Commander OPNsense plugin (os-nebula-commander)
 # SPDX-License-Identifier: GPL-3.0-or-later
 #}

<script>
    'use strict';

    function ncText(value) {
        return $('<span/>').text(value === null || value === undefined || value === '' ? '-' : String(value));
    }

    function ncCell(value) {
        return $('<td/>').append(ncText(value));
    }

    function ncError(target, data) {
        const msg = (data && data.message) ? data.message : "{{ lang._('The request failed.') }}";
        $(target).removeClass('hidden alert-success').addClass('alert alert-danger').text(msg);
    }

    function ncOk(target, msg) {
        $(target).removeClass('hidden alert-danger').addClass('alert alert-success').text(msg);
    }

    function ncStateLabel(state) {
        const cls = {connected: 'label-success', error: 'label-danger', connecting: 'label-warning'}[state] || 'label-default';
        return $('<span class="label"/>').addClass(cls).text(state || 'unknown');
    }

    function ncCertExpiry(cert) {
        if (!cert || !cert.not_after) {
            return '-';
        }
        const days = Math.floor((new Date(cert.not_after) - new Date()) / 86400000);
        return cert.not_after.replace('T', ' ').replace('Z', ' UTC') + ' (' + days + " {{ lang._('days') }})";
    }

    function ncManageUrl(net) {
        /* The Nodes page has no per-node link yet. */
        if (!net.server) {
            return null;
        }
        return net.server.replace(/\/+$/, '') + '/nodes';
    }

    /* ---- Status ---------------------------------------------------------------------- */
    function ncLoadStatus() {
        ajaxGet('/api/nebulacommander/status/get', {}, function (data) {
            const $body = $('#nc-status-networks tbody').empty();
            if (!data || data.status !== 'ok') {
                ncError('#nc-status-msg', data);
                return;
            }
            $('#nc-status-msg').addClass('hidden');
            $('#nc-status-running').empty().append(
                $('<span class="label"/>').addClass(data.running ? 'label-success' : 'label-default')
                    .text(data.running ? "{{ lang._('running') }}" : "{{ lang._('stopped') }}")
            );
            $('#nc-status-sa-running').empty().append(
                $('<span class="label"/>').addClass(data.standalone_running ? 'label-success' : 'label-default')
                    .text(data.standalone_running ? "{{ lang._('running') }}" : "{{ lang._('stopped') }}")
            );
            $('#nc-status-version').empty().append(ncText(data.nebula_version));
            const standalone = data.standalone || [];
            if (!data.networks.length && !standalone.length) {
                $body.append($('<tr/>').append($('<td colspan="7"/>').text("{{ lang._('Not enrolled in any network yet: enroll on the Networks tab.') }}")));
            }
            standalone.forEach(function (net) {
                const cert = net.certificate || {};
                const st = net.status || {};
                const unsafe = cert.unsafe_networks || [];
                const subnets = unsafe.filter(function (r) { return r !== '0.0.0.0/0' && r !== '::/0'; });
                const roles = [];
                if (subnets.length) {
                    roles.push("{{ lang._('Subnet router') }}: " + subnets.join(', '));
                }
                if (subnets.length !== unsafe.length) {
                    roles.push("{{ lang._('Exit node') }}");
                }
                $body.append($('<tr/>')
                    .append($('<td/>').append(ncText(net.name)).append(' ').append($('<span class="label label-info"/>').text("{{ lang._('standalone') }}")))
                    .append(ncCell(cert.name))
                    .append(ncCell(net.overlay_ip))
                    .append($('<td/>').append(ncSaStateLabel(st.state)).append(' ').append(ncText(st.message)))
                    .append(ncCell((st.updated_at || '').replace('T', ' ').replace('Z', '')))
                    .append(ncCell(ncCertExpiry(cert)))
                    .append(ncCell(roles.join('; '))));
            });
            data.networks.forEach(function (net) {
                const routing = net.routing || {};
                const roles = [];
                if ((routing.routes || []).length) {
                    roles.push("{{ lang._('Subnet router') }}: " + routing.routes.join(', '));
                }
                if (routing.exit_node) {
                    roles.push("{{ lang._('Exit node') }}");
                }
                $body.append($('<tr/>')
                    .append(ncCell(net.name || net.id))
                    .append(ncCell(net.hostname))
                    .append(ncCell(net.overlay_ip))
                    .append($('<td/>').append(ncStateLabel((net.status || {}).state)).append(' ').append(ncText((net.status || {}).message)))
                    .append(ncCell(((net.status || {}).updated_at || '').replace('T', ' ').replace(/\..*$/, '')))
                    .append(ncCell(ncCertExpiry(net.certificate)))
                    .append(ncCell(roles.join('; '))));
            });
        });
    }

    /* ---- Networks -------------------------------------------------------------------- */
    function ncLoadNetworks() {
        ajaxGet('/api/nebulacommander/networks/list', {}, function (data) {
            const $body = $('#nc-networks tbody').empty();
            if (!data || data.status !== 'ok') {
                ncError('#nc-networks-msg', data);
                return;
            }
            if (!data.networks.length) {
                $body.append($('<tr/>').append($('<td colspan="6"/>').text("{{ lang._('No networks yet.') }}")));
            }
            data.networks.forEach(function (net) {
                const $remove = $('<button type="button" class="btn btn-xs btn-danger"/>')
                    .append('<i class="fa fa-trash fa-fw"></i>')
                    .attr('title', "{{ lang._('Remove') }}")
                    .on('click', function () { ncRemoveNetwork(net); });
                $body.append($('<tr/>')
                    .append(ncCell(net.name || net.id))
                    .append(ncCell(net.server))
                    .append(ncCell(net.hostname))
                    .append(ncCell(net.overlay_ip))
                    .append(ncCell(net.tun_dev))
                    .append($('<td/>').append($remove)));
            });
        });
    }

    function ncRemoveNetwork(net) {
        BootstrapDialog.confirm({
            title: "{{ lang._('Remove network') }}",
            message: "{{ lang._('Leave the network %s? Nebula stops for it and its firewall rules are removed. Enrolling again needs a new code.') }}".replace('%s', net.name || net.id),
            type: BootstrapDialog.TYPE_DANGER,
            btnOKLabel: "{{ lang._('Remove') }}",
            callback: function (result) {
                if (!result) {
                    return;
                }
                ajaxCall('/api/nebulacommander/networks/remove/' + encodeURIComponent(net.id), {}, function (data) {
                    if (!data || data.status !== 'ok') {
                        ncError('#nc-networks-msg', data);
                    } else {
                        ncOk('#nc-networks-msg', "{{ lang._('Network removed.') }}");
                    }
                    ncLoadNetworks();
                });
            }
        });
    }

    /* ---- Routes ---------------------------------------------------------------------- */
    function ncRouteAction(action, net, route) {
        ajaxCall('/api/nebulacommander/routes/' + action, {network: net.id, route: route.route, via: route.via || ''}, function (data) {
            if (!data || data.status !== 'ok') {
                ncError('#nc-routes-msg', data);
            } else {
                ncOk('#nc-routes-msg', action === 'accept' ? "{{ lang._('Route accepted.') }}" : "{{ lang._('Route removed.') }}");
            }
            ncLoadRoutes();
        });
    }

    function ncLoadRoutes() {
        ajaxGet('/api/nebulacommander/routes/list', {}, function (data) {
            const $nets = $('#nc-routes-networks').empty();
            const $avail = $('#nc-routes-available tbody').empty();
            if (!data || data.status !== 'ok') {
                ncError('#nc-routes-msg', data);
                return;
            }
            (data.available_subnets || []).forEach(function (s) {
                $avail.append($('<tr/>')
                    .append(ncCell(s.descr ? s.descr + ' (' + s.interface + ')' : s.interface))
                    .append(ncCell(s.cidr))
                    .append(ncCell(s.kind)));
            });
            if (!(data.available_subnets || []).length) {
                $avail.append($('<tr/>').append($('<td colspan="3"/>').text("{{ lang._('No interfaces with an IPv4 subnet found.') }}")));
            }
            if (!data.networks.length) {
                $nets.append($('<p/>').text("{{ lang._('Not enrolled in any network yet.') }}"));
            }
            data.networks.forEach(function (net) {
                const $box = $('<div class="content-box" style="margin-bottom: 1em; padding: 0.5em 1em;"/>');
                $box.append($('<h3/>').text(net.name || net.id));

                /* advertised by this router (decided in Nebula Commander) */
                const advertised = net.advertised_routes || [];
                const subnets = advertised.filter(function (r) { return r !== '0.0.0.0/0' && r !== '::/0'; });
                const exit = advertised.length !== subnets.length;
                const routing = net.routing || {};
                const $adv = $('<table class="table table-condensed table-striped"/>').append(
                    $('<thead/>').append($('<tr/>')
                        .append($('<th/>').text("{{ lang._('Advertised by this firewall') }}"))
                        .append($('<th/>').text("{{ lang._('Firewall rules') }}"))));
                const $advBody = $('<tbody/>').appendTo($adv);
                subnets.forEach(function (r) {
                    const applied = (routing.routes || []).indexOf(r) >= 0;
                    $advBody.append($('<tr/>').append(ncCell(r)).append(ncCell(applied ? "{{ lang._('applied') }}" : "{{ lang._('pending') }}")));
                });
                $advBody.append($('<tr/>')
                    .append(ncCell("{{ lang._('Exit node') }}: " + (exit ? "{{ lang._('yes') }}" : "{{ lang._('no') }}")))
                    .append(ncCell(exit ? (routing.exit_node ? "{{ lang._('applied: overlay NAT to WAN') }}" : "{{ lang._('pending') }}") : '')));
                $box.append($adv);
                const manage = ncManageUrl(net);
                const $p = $('<p/>').text("{{ lang._('Routes and the exit node are advertised by an administrator in Nebula Commander, which re-signs the certificate of this firewall. This page shows the result.') }} ");
                if (manage) {
                    $p.append($('<a target="_blank" rel="noopener noreferrer"/>').attr('href', manage).text("{{ lang._('Manage in Nebula Commander') }}"));
                }
                $box.append($p);

                /* offered by other routers (site-to-site) */
                const $off = $('<table class="table table-condensed table-striped"/>').append(
                    $('<thead/>').append($('<tr/>')
                        .append($('<th/>').text("{{ lang._('Routes from other routers') }}"))
                        .append($('<th/>').text("{{ lang._('Via') }}"))
                        .append($('<th/>').text("{{ lang._('Used') }}"))
                        .append($('<th/>'))));
                const $offBody = $('<tbody/>').appendTo($off);
                (net.offered_routes || []).forEach(function (r) {
                    const $btn = $('<button type="button" class="btn btn-xs"/>')
                        .addClass(r.accepted ? 'btn-default' : 'btn-primary')
                        .text(r.accepted ? "{{ lang._('Stop using') }}" : "{{ lang._('Use') }}")
                        .on('click', function () { ncRouteAction(r.accepted ? 'reject' : 'accept', net, r); });
                    $offBody.append($('<tr/>')
                        .append(ncCell(r.route))
                        .append(ncCell((r.via_name ? r.via_name + ' ' : '') + (r.via || '')))
                        .append(ncCell(r.accepted ? "{{ lang._('yes') }}" : "{{ lang._('no') }}"))
                        .append($('<td/>').append($btn)));
                });
                if (!(net.offered_routes || []).length) {
                    $offBody.append($('<tr/>').append($('<td colspan="4"/>').text("{{ lang._('None offered to this firewall.') }}")));
                }
                $box.append($off);
                $nets.append($box);
            });
        });
    }


    /* ---- Standalone networks --------------------------------------------------------- */
    function ncSaStateLabel(state) {
        const cls = {running: 'label-success', error: 'label-danger', disabled: 'label-default', stopped: 'label-default'}[state] || 'label-warning';
        return $('<span class="label"/>').addClass(cls).text(state || "{{ lang._('waiting') }}");
    }


    /* structured form rows */
    function ncSaInput(cls, value, placeholder, width) {
        return $('<input type="text" class="form-control input-sm"/>').addClass(cls).val(value || '')
            .attr('placeholder', placeholder || '').css('min-width', width || '6em');
    }

    function ncSaSelect(cls, options, value) {
        const $s = $('<select class="form-control input-sm"/>').addClass(cls);
        options.forEach(function (o) { $s.append($('<option/>').val(o[0]).text(o[1])); });
        return $s.val(value || options[0][0]);
    }

    function ncSaDelBtn() {
        return $('<button type="button" class="btn btn-xs btn-default"/>').append($('<i class="fa fa-times fa-fw"/>'))
            .on('click', function () { $(this).closest('tr').remove(); });
    }

    const ncSaRowMakers = {
        lighthouses: function (r) {
            r = r || {};
            return $('<tr/>')
                .append($('<td/>').append(ncSaInput('f-ip', r.ip, '10.99.0.1')))
                .append($('<td style="width: 60%"/>').append(ncSaInput('f-addresses', (r.addresses || []).join(', '), '203.0.113.10:4242')))
                .append($('<td/>').append(ncSaDelBtn()));
        },
        routes: function (r) {
            r = r || {};
            return $('<tr/>')
                .append($('<td/>').append(ncSaInput('f-route', r.route, '192.168.20.0/24')))
                .append($('<td/>').append($('<span/>').text("{{ lang._('via') }}")))
                .append($('<td/>').append(ncSaInput('f-via', r.via, '10.99.0.5')))
                .append($('<td/>').append(ncSaDelBtn()));
        },
        inbound: function (r) {
            r = r || {port: 'any', proto: 'any', kind: 'any'};
            const $kind = ncSaSelect('f-kind', [['any', "{{ lang._('any host') }}"], ['group', "{{ lang._('group') }}"], ['cidr', 'CIDR'], ['host', "{{ lang._('host (certificate name)') }}"]], r.kind);
            const $value = ncSaInput('f-value', r.value, 'admins');
            const sync = function () { $value.prop('disabled', $kind.val() === 'any'); };
            $kind.on('change', sync);
            sync();
            return $('<tr/>')
                .append($('<td/>').append(ncSaInput('f-port', r.port === undefined ? 'any' : String(r.port), 'any / 443 / 8000-8100', '5em')))
                .append($('<td/>').append(ncSaSelect('f-proto', [['any', 'any'], ['tcp', 'tcp'], ['udp', 'udp'], ['icmp', 'icmp']], r.proto)))
                .append($('<td/>').append($kind))
                .append($('<td/>').append($value))
                .append($('<td/>').append(ncSaInput('f-local', r.local_cidr, '192.168.56.0/24')))
                .append($('<td/>').append(ncSaDelBtn()));
        }
    };

    function ncSaFillForm(form) {
        form = form || {lighthouses: [{}], listen_port: 0, punchy: true, unsafe_routes: [],
                        inbound: [{port: 'any', proto: 'icmp', kind: 'any'}]};
        ['lighthouses', 'routes', 'inbound'].forEach(function (t) { $('#nc-sa-f-' + t + ' tbody').empty(); });
        (form.lighthouses || []).forEach(function (r) { $('#nc-sa-f-lighthouses tbody').append(ncSaRowMakers.lighthouses(r)); });
        (form.unsafe_routes || []).forEach(function (r) { $('#nc-sa-f-routes tbody').append(ncSaRowMakers.routes(r)); });
        (form.inbound || []).forEach(function (r) { $('#nc-sa-f-inbound tbody').append(ncSaRowMakers.inbound(r)); });
        $('#nc-sa-f-am-lighthouse').prop('checked', !!form.am_lighthouse);
        $('#nc-sa-f-port').val(form.listen_port || 0);
        $('#nc-sa-f-punchy').prop('checked', form.punchy !== false);
    }

    function ncSaCollectForm() {
        const rows = function (t, fn) { return $('#nc-sa-f-' + t + ' tbody tr').map(function () { return fn($(this)); }).get(); };
        return {
            lighthouses: rows('lighthouses', function ($r) {
                return {ip: $r.find('.f-ip').val(), addresses: $r.find('.f-addresses').val()};
            }),
            am_lighthouse: $('#nc-sa-f-am-lighthouse').is(':checked'),
            listen_port: $('#nc-sa-f-port').val(),
            punchy: $('#nc-sa-f-punchy').is(':checked'),
            unsafe_routes: rows('routes', function ($r) { return {route: $r.find('.f-route').val(), via: $r.find('.f-via').val()}; }),
            inbound: rows('inbound', function ($r) {
                return {port: $r.find('.f-port').val(), proto: $r.find('.f-proto').val(), kind: $r.find('.f-kind').val(),
                        value: $r.find('.f-value').val(), local_cidr: $r.find('.f-local').val()};
            })
        };
    }

    function ncSaMode(mode) {
        $('input[name="nc-sa-mode"][value="' + mode + '"]').prop('checked', true);
        $('.nc-sa-mode-form').toggleClass('hidden', mode !== 'form');
        $('.nc-sa-mode-paste').toggleClass('hidden', mode !== 'paste');
        /* The form has no pki section: the certificate fields are always needed there. */
        if (mode === 'form') {
            $('.nc-sa-pem').removeClass('hidden');
        }
    }

    function ncSaReset() {
        $('#nc-sa-id').val('');
        $('#nc-sa-name, #nc-sa-config, #nc-sa-ca, #nc-sa-cert, #nc-sa-key').val('');
        $('.nc-sa-file').val('');
        $('#nc-sa-form-title').text("{{ lang._('Add a Nebula config') }}");
        $('#nc-sa-cancel').addClass('hidden');
        $('#nc-sa-pem-help').text("{{ lang._('These replace pki.ca, pki.cert and pki.key in the config. They are stored inline in the saved config, readable by root only.') }}");
        $('.nc-sa-pem').addClass('hidden');
        ncSaFillForm(null);
        ncSaMode($('input[name="nc-sa-mode"]:checked').val() || 'paste');
    }

    function ncSaEdit(net) {
        ncSaReset();
        $('#nc-sa-id').val(net.id);
        $('#nc-sa-name').val(net.name);
        $('#nc-sa-form-title').text("{{ lang._('Replace the config of %s') }}".replace('%s', net.name));
        $('#nc-sa-pem-help').text("{{ lang._('Leave these empty to keep the certificates and key already saved (unless the new config carries its own).') }}");
        $('.nc-sa-pem').removeClass('hidden');
        $('#nc-sa-cancel').removeClass('hidden');
        if (net.form) {
            ncSaFillForm(net.form);
            ncSaMode('form');
        } else {
            $('#nc-sa-config').val(net.config_public || '');
            ncSaMode('paste');
        }
        $('#nc-sa-name')[0].scrollIntoView();
    }

    function ncLoadStandalone() {
        ajaxGet('/api/nebulacommander/standalone/list', {}, function (data) {
            const $body = $('#nc-sa tbody').empty();
            if (!data || data.status !== 'ok') {
                ncError('#nc-sa-msg', data);
                return;
            }
            if (!data.standalone.length) {
                $body.append($('<tr/>').append($('<td colspan="7"/>').text("{{ lang._('None yet.') }}")));
            }
            data.standalone.forEach(function (net) {
                const cert = net.certificate || {};
                const st = net.status || {};
                const routes = (cert.unsafe_networks || []).join(', ');
                const $toggle = $('<button type="button" class="btn btn-xs btn-default"/>')
                    .text(net.enabled ? "{{ lang._('Disable') }}" : "{{ lang._('Enable') }}")
                    .on('click', function () {
                        ajaxCall('/api/nebulacommander/standalone/enable/' + net.id + '/' + (net.enabled ? '0' : '1'), {}, function (d) {
                            if (!d || d.status !== 'ok') { ncError('#nc-sa-msg', d); return; }
                            setTimeout(ncLoadStandalone, 2500);
                        });
                    });
                const $edit = $('<button type="button" class="btn btn-xs btn-default"/>')
                    .attr('title', "{{ lang._('Replace config') }}").append($('<i class="fa fa-pencil fa-fw"/>'))
                    .on('click', function () { ncSaEdit(net); });
                const $del = $('<button type="button" class="btn btn-xs btn-danger"/>')
                    .attr('title', "{{ lang._('Remove') }}").append($('<i class="fa fa-trash fa-fw"/>'))
                    .on('click', function () {
                        BootstrapDialog.confirm({
                            title: "{{ lang._('Remove standalone network') }}",
                            message: "{{ lang._('Stop Nebula for %s and delete its config, certificates and key from this firewall?') }}".replace('%s', net.name),
                            type: BootstrapDialog.TYPE_DANGER,
                            btnOKLabel: "{{ lang._('Remove') }}",
                            callback: function (ok) {
                                if (!ok) { return; }
                                ajaxCall('/api/nebulacommander/standalone/remove/' + net.id, {}, function (d) {
                                    if (!d || d.status !== 'ok') { ncError('#nc-sa-msg', d); return; }
                                    ncOk('#nc-sa-msg', "{{ lang._('Removed.') }}");
                                    setTimeout(ncLoadStandalone, 2500);
                                });
                            }
                        });
                    });
                $body.append($('<tr/>')
                    .append(ncCell(net.name))
                    .append(ncCell(cert.name ? cert.name + ' (' + (cert.networks || []).join(', ') + ')' : ''))
                    .append(ncCell(net.overlay_ip))
                    .append(ncCell(net.tun_dev))
                    .append(ncCell(routes))
                    .append($('<td/>').append(ncSaStateLabel(st.state)).append(' ').append(ncText(st.message)))
                    .append($('<td style="white-space: nowrap;"/>').append($toggle).append(' ').append($edit).append(' ').append($del)));
            });
        });
    }

    $(document).ready(function () {
        mapDataToFormUI({'frmGeneral': '/api/nebulacommander/general/get'}).done(function () {
            formatTokenizersUI();
            $('.selectpicker').selectpicker('refresh');
            updateServiceControlUI('nebulacommander');
        });

        $('#reconfigureAct').SimpleActionButton({
            onPreAction: function () {
                const dfObj = new $.Deferred();
                saveFormToEndpoint('/api/nebulacommander/general/set', 'frmGeneral',
                    function () { dfObj.resolve(); }, true, function () { dfObj.reject(); });
                return dfObj;
            },
            onAction: function () {
                updateServiceControlUI('nebulacommander');
                ncLoadStatus();
            }
        });

        $('#nc-enroll').on('click', function () {
            const $btn = $(this).prop('disabled', true);
            ajaxCall('/api/nebulacommander/networks/enroll', {server: $('#nc-server').val(), code: $('#nc-code').val()}, function (data) {
                $btn.prop('disabled', false);
                if (!data || data.status !== 'ok') {
                    ncError('#nc-networks-msg', data);
                    return;
                }
                $('#nc-code').val('');
                let msg = "{{ lang._('Enrolled in %s.') }}".replace('%s', (data.network && (data.network.name || data.network.id)) || '');
                if (!data.service_running) {
                    msg += " {{ lang._('Enable the service on the Settings tab to connect.') }}";
                }
                ncOk('#nc-networks-msg', msg);
                ncLoadNetworks();
            });
        });

        $('.nc-sa-file').on('change', function () {
            const file = this.files && this.files[0];
            const target = $(this).data('target');
            if (!file) { return; }
            if (file.size > 262144) {
                ncError('#nc-sa-msg', {message: "{{ lang._('The file is too large.') }}"});
                return;
            }
            const reader = new FileReader();
            reader.onload = function () { $(target).val(reader.result); };
            reader.readAsText(file);
        });

        $('#nc-sa-pem-toggle').on('click', function (e) {
            e.preventDefault();
            $('.nc-sa-pem').toggleClass('hidden');
        });

        $('#nc-sa-cancel').on('click', function () { ncSaReset(); });

        $('input[name="nc-sa-mode"]').on('change', function () { ncSaMode($(this).val()); });
        $('.nc-sa-f-add').on('click', function () {
            const t = $(this).data('table');
            $('#nc-sa-f-' + t + ' tbody').append(ncSaRowMakers[t]());
        });
        ncSaFillForm(null);

        $('#nc-sa-save').on('click', function () {
            const $btn = $(this).prop('disabled', true);
            const useForm = $('input[name="nc-sa-mode"]:checked').val() === 'form';
            ajaxCall('/api/nebulacommander/standalone/save', {
                id: $('#nc-sa-id').val(),
                name: $('#nc-sa-name').val(),
                config: useForm ? '' : $('#nc-sa-config').val(),
                form: useForm ? JSON.stringify(ncSaCollectForm()) : '',
                ca: $('#nc-sa-ca').val(),
                cert: $('#nc-sa-cert').val(),
                key: $('#nc-sa-key').val()
            }, function (data) {
                $btn.prop('disabled', false);
                if (!data || data.status !== 'ok') {
                    ncError('#nc-sa-msg', data);
                    return;
                }
                let msg = "{{ lang._('Saved %s: Nebula accepted the config.') }}".replace('%s', data.saved.name);
                if (!data.service_running) {
                    msg += " {{ lang._('Enable the service on the Settings tab to start it.') }}";
                }
                ncOk('#nc-sa-msg', msg);
                ncSaReset();
                setTimeout(ncLoadStandalone, 2500);
            });
        });

        $('#nc-poll').on('click', function () {
            ajaxCall('/api/nebulacommander/networks/poll', {}, function (data) {
                if (!data || data.status !== 'ok') {
                    ncError('#nc-status-msg', data);
                    return;
                }
                ncOk('#nc-status-msg', "{{ lang._('Polling now: refresh in a few seconds.') }}");
                setTimeout(ncLoadStatus, 4000);
            });
        });

        const loaders = {status: ncLoadStatus, networks: function () { ncLoadNetworks(); ncLoadStandalone(); }, routes: ncLoadRoutes};
        $('#maintabs a[data-toggle="tab"]').on('shown.bs.tab', function (e) {
            const tab = $(e.target).attr('href').substr(1);
            if (loaders[tab]) {
                loaders[tab]();
            }
        });
        const hash = window.location.hash.substr(1);
        if (hash && $('#maintabs a[href="#' + hash + '"]').length) {
            $('#maintabs a[href="#' + hash + '"]').tab('show');
        }
        if (!hash || hash === 'status') {
            ncLoadStatus();
        }
        $(window).on('hashchange', function () {
            const h = window.location.hash.substr(1);
            $('#maintabs a[href="#' + h + '"]').tab('show');
        });
    });
</script>

<style>
    /* Brand colours (purple 700-950, gold 300/400) are fixed, as in the apps, so the card
       looks the same in every OPNsense theme. */
    a.nc-cloud-promo {
        display: flex; align-items: center; gap: 14px; max-width: 640px; margin-top: 1.5em;
        padding: 14px 16px; border-radius: 12px; text-decoration: none;
        background-image: linear-gradient(115deg, #4d0c7d 0%, #33055d 45%, #14051f 100%);
        box-shadow: inset 0 0 0 1px rgba(208, 184, 74, 0.18);
    }
    a.nc-cloud-promo:hover, a.nc-cloud-promo:focus { text-decoration: none; }
    .nc-cloud-text { display: flex; flex-direction: column; gap: 1px; flex: 1; }
    .nc-cloud-eyebrow { color: #d0b84a; font-weight: 800; font-size: 0.75em; letter-spacing: 0.14em; }
    .nc-cloud-head { color: #f4eefb; font-weight: 700; font-size: 1.07em; }
    .nc-cloud-sub { color: #cdbfe0; font-size: 0.86em; }
    .nc-cloud-cta { background-color: #d0b84a; color: #14051f; border-radius: 999px; padding: 5px 14px;
        font-weight: 700; white-space: nowrap; }
    a.nc-cloud-promo:hover .nc-cloud-cta, a.nc-cloud-promo:focus-visible .nc-cloud-cta { background-color: #dfcc73; }
</style>

<ul class="nav nav-tabs" data-tabs="tabs" id="maintabs">
    <li class="active"><a data-toggle="tab" href="#status">{{ lang._('Status') }}</a></li>
    <li><a data-toggle="tab" href="#networks">{{ lang._('Networks') }}</a></li>
    <li><a data-toggle="tab" href="#routes">{{ lang._('Routes') }}</a></li>
    <li><a data-toggle="tab" href="#settings">{{ lang._('Settings') }}</a></li>
</ul>

<div class="tab-content content-box">
    <div id="status" class="tab-pane fade in active">
        <div id="nc-status-msg" class="hidden" role="alert"></div>
        <table class="table table-condensed">
            <tbody>
                <tr><td style="width: 22%">{{ lang._('Service') }}</td><td id="nc-status-running">-</td></tr>
                <tr><td>{{ lang._('Standalone networks') }}</td><td id="nc-status-sa-running">-</td></tr>
                <tr><td>{{ lang._('Nebula version') }}</td><td id="nc-status-version">-</td></tr>
            </tbody>
        </table>
        <table id="nc-status-networks" class="table table-condensed table-striped">
            <thead>
                <tr>
                    <th>{{ lang._('Network') }}</th>
                    <th>{{ lang._('Node') }}</th>
                    <th>{{ lang._('Overlay IP') }}</th>
                    <th>{{ lang._('State') }}</th>
                    <th>{{ lang._('Last update') }}</th>
                    <th>{{ lang._('Certificate expires') }}</th>
                    <th>{{ lang._('Role') }}</th>
                </tr>
            </thead>
            <tbody></tbody>
        </table>
        <div style="padding: 0 0 1em 0.5em;">
            <button class="btn btn-default" id="nc-poll" type="button"><i class="fa fa-refresh fa-fw"></i> {{ lang._('Poll now') }}</button>
        </div>
    </div>

    <div id="networks" class="tab-pane fade in">
        <div id="nc-networks-msg" class="hidden" role="alert"></div>
        <table id="nc-networks" class="table table-condensed table-striped">
            <thead>
                <tr>
                    <th>{{ lang._('Network') }}</th>
                    <th>{{ lang._('Server') }}</th>
                    <th>{{ lang._('Node') }}</th>
                    <th>{{ lang._('Overlay IP') }}</th>
                    <th>{{ lang._('Device') }}</th>
                    <th></th>
                </tr>
            </thead>
            <tbody></tbody>
        </table>
        <div style="padding: 0 1em 1em 0.5em;">
            <h3>{{ lang._('Enroll in a network') }}</h3>
            <p>{{ lang._('Create the node in Nebula Commander, generate an enrollment code for it, and enter both here.') }}</p>
            <table class="table table-condensed">
                <tbody>
                    <tr>
                        <td style="width: 22%"><label for="nc-server">{{ lang._('Server URL') }}</label></td>
                        <td><input type="text" id="nc-server" class="form-control" placeholder="https://nc.example.com" autocomplete="off"/></td>
                    </tr>
                    <tr>
                        <td><label for="nc-code">{{ lang._('Enrollment code') }}</label></td>
                        <td><input type="text" id="nc-code" class="form-control" autocomplete="off" spellcheck="false"/></td>
                    </tr>
                </tbody>
            </table>
            <button class="btn btn-primary" id="nc-enroll" type="button">{{ lang._('Enroll') }}</button>

            {# Nebula Commander Cloud ad, the same card the desktop apps show next to Add network. #}
            <a class="nc-cloud-promo" href="https://cloud.nebulacdr.net/pricing" target="_blank" rel="noopener noreferrer"
               title="cloud.nebulacdr.net/pricing"
               aria-label="{{ lang._('Nebula Commander Cloud: your mesh, without the maintenance. Learn more') }}">
                <span class="nc-cloud-text">
                    <span class="nc-cloud-eyebrow">{{ lang._('NEBULA COMMANDER CLOUD') }}</span>
                    <span class="nc-cloud-head">{{ lang._('Your mesh, without the maintenance.') }}</span>
                    <span class="nc-cloud-sub">{{ lang._('Hosted, backed up and kept up to date for you.') }}</span>
                </span>
                <span class="nc-cloud-cta">{{ lang._('Learn more') }} &rarr;</span>
            </a>
        </div>

        <div style="padding: 0 1em 1em 0.5em;">
            <h3>{{ lang._('Standalone Nebula networks') }}</h3>
            <p>{{ lang._('Run a plain Nebula config without a Nebula Commander server. Nebula applies the firewall section of the config; the subnets in the host certificate get the same automatic firewall rules as Nebula Commander routes (0.0.0.0/0 in the certificate makes this firewall an exit node).') }}</p>
            <div id="nc-sa-msg" class="hidden" role="alert" style="white-space: pre-line;"></div>
            <table id="nc-sa" class="table table-condensed table-striped">
                <thead>
                    <tr>
                        <th>{{ lang._('Name') }}</th>
                        <th>{{ lang._('Certificate') }}</th>
                        <th>{{ lang._('Overlay IP') }}</th>
                        <th>{{ lang._('Device') }}</th>
                        <th>{{ lang._('Routes from certificate') }}</th>
                        <th>{{ lang._('State') }}</th>
                        <th></th>
                    </tr>
                </thead>
                <tbody></tbody>
            </table>

            <h4 id="nc-sa-form-title">{{ lang._('Add a Nebula config') }}</h4>
            <input type="hidden" id="nc-sa-id" value=""/>
            <table class="table table-condensed">
                <tbody>
                    <tr>
                        <td style="width: 22%"><label for="nc-sa-name">{{ lang._('Name') }}</label></td>
                        <td><input type="text" id="nc-sa-name" class="form-control" maxlength="32" autocomplete="off"/></td>
                    </tr>
                    <tr>
                        <td>{{ lang._('Configure by') }}</td>
                        <td>
                            <label class="radio-inline"><input type="radio" name="nc-sa-mode" value="paste" checked="checked"/> {{ lang._('Pasting or uploading a config.yaml') }}</label>
                            <label class="radio-inline"><input type="radio" name="nc-sa-mode" value="form"/> {{ lang._('Filling in a form') }}</label>
                        </td>
                    </tr>
                    <tr class="nc-sa-mode-form hidden">
                        <td>
                            {{ lang._('Lighthouses') }}
                            <div class="text-muted small">{{ lang._('Overlay IP, and the public addresses (host:port, comma separated) it is reached at.') }}</div>
                        </td>
                        <td>
                            <table class="table table-condensed" id="nc-sa-f-lighthouses"><tbody></tbody></table>
                            <button type="button" class="btn btn-xs btn-default nc-sa-f-add" data-table="lighthouses"><i class="fa fa-plus fa-fw"></i> {{ lang._('Add lighthouse') }}</button>
                        </td>
                    </tr>
                    <tr class="nc-sa-mode-form hidden">
                        <td><label for="nc-sa-f-am-lighthouse">{{ lang._('This firewall is a lighthouse') }}</label></td>
                        <td><input type="checkbox" id="nc-sa-f-am-lighthouse"/> <span class="text-muted small">{{ lang._('Give it a fixed listen port and allow that port on WAN.') }}</span></td>
                    </tr>
                    <tr class="nc-sa-mode-form hidden">
                        <td><label for="nc-sa-f-port">{{ lang._('Listen port') }}</label></td>
                        <td><input type="text" id="nc-sa-f-port" class="form-control" style="max-width: 10em;" value="0"/> <span class="text-muted small">{{ lang._('0 picks a random port (enough unless this firewall is a lighthouse).') }}</span></td>
                    </tr>
                    <tr class="nc-sa-mode-form hidden">
                        <td><label for="nc-sa-f-punchy">{{ lang._('NAT hole punching') }}</label></td>
                        <td><input type="checkbox" id="nc-sa-f-punchy" checked="checked"/></td>
                    </tr>
                    <tr class="nc-sa-mode-form hidden">
                        <td>
                            {{ lang._('Routes through other nodes') }}
                            <div class="text-muted small">{{ lang._('Subnets behind another Nebula node (its certificate must carry them).') }}</div>
                        </td>
                        <td>
                            <table class="table table-condensed" id="nc-sa-f-routes"><tbody></tbody></table>
                            <button type="button" class="btn btn-xs btn-default nc-sa-f-add" data-table="routes"><i class="fa fa-plus fa-fw"></i> {{ lang._('Add route') }}</button>
                        </td>
                    </tr>
                    <tr class="nc-sa-mode-form hidden">
                        <td>
                            {{ lang._('Inbound firewall rules') }}
                            <div class="text-muted small">{{ lang._('What may reach this firewall over Nebula. Traffic to the subnets in its certificate also needs "To subnet" set to that subnet. Outbound is always allowed. No rules: nothing comes in.') }}</div>
                        </td>
                        <td>
                            <table class="table table-condensed" id="nc-sa-f-inbound">
                                <thead><tr>
                                    <th>{{ lang._('Port') }}</th><th>{{ lang._('Protocol') }}</th><th>{{ lang._('From') }}</th>
                                    <th>{{ lang._('Group, CIDR or host') }}</th><th>{{ lang._('To subnet') }}</th><th></th>
                                </tr></thead>
                                <tbody></tbody>
                            </table>
                            <button type="button" class="btn btn-xs btn-default nc-sa-f-add" data-table="inbound"><i class="fa fa-plus fa-fw"></i> {{ lang._('Add rule') }}</button>
                        </td>
                    </tr>
                    <tr class="nc-sa-mode-paste">
                        <td>
                            <label for="nc-sa-config">config.yaml</label>
                            <div class="text-muted small">{{ lang._('Paste it, or load the file. tun.dev is set by the plugin.') }}</div>
                        </td>
                        <td>
                            <input type="file" class="nc-sa-file" data-target="#nc-sa-config" accept=".yaml,.yml,.conf,text/yaml,text/plain" style="margin-bottom: 4px;"/>
                            <textarea id="nc-sa-config" class="form-control" rows="12" spellcheck="false" style="font-family: monospace;"></textarea>
                        </td>
                    </tr>
                    <tr class="nc-sa-mode-paste">
                        <td colspan="2">
                            <a href="#" id="nc-sa-pem-toggle">{{ lang._('Certificates and key, if they are files rather than inside the config') }}</a>
                        </td>
                    </tr>
{% for pem in [['ca', 'CA certificate (ca.crt)'], ['cert', 'Host certificate (host.crt)'], ['key', 'Host private key (host.key)']] %}
                    <tr class="nc-sa-pem hidden">
                        <td><label for="nc-sa-{{ pem[0] }}">{{ lang._(pem[1]) }}</label></td>
                        <td>
                            <input type="file" class="nc-sa-file" data-target="#nc-sa-{{ pem[0] }}" style="margin-bottom: 4px;"/>
                            <textarea id="nc-sa-{{ pem[0] }}" class="form-control" rows="4" spellcheck="false" autocomplete="off" style="font-family: monospace;"></textarea>
                        </td>
                    </tr>
{% endfor %}
                    <tr class="nc-sa-pem hidden">
                        <td></td>
                        <td class="text-muted small" id="nc-sa-pem-help">{{ lang._('These replace pki.ca, pki.cert and pki.key in the config. They are stored inline in the saved config, readable by root only.') }}</td>
                    </tr>
                </tbody>
            </table>
            <button class="btn btn-primary" id="nc-sa-save" type="button">{{ lang._('Check and save') }}</button>
            <button class="btn btn-default hidden" id="nc-sa-cancel" type="button">{{ lang._('Cancel') }}</button>
        </div>
    </div>

    <div id="routes" class="tab-pane fade in">
        <div id="nc-routes-msg" class="hidden" role="alert"></div>
        <div id="nc-routes-networks" style="padding: 0.5em;"></div>
        <div style="padding: 0 0.5em 1em 0.5em;">
            <h3>{{ lang._('Subnets this firewall can advertise') }}</h3>
            <p>{{ lang._('Reported to Nebula Commander, where an administrator picks which ones this firewall routes for the network.') }}</p>
            <table id="nc-routes-available" class="table table-condensed table-striped">
                <thead>
                    <tr>
                        <th>{{ lang._('Interface') }}</th>
                        <th>{{ lang._('Subnet') }}</th>
                        <th>{{ lang._('Kind') }}</th>
                    </tr>
                </thead>
                <tbody></tbody>
            </table>
        </div>
    </div>

    <div id="settings" class="tab-pane fade in">
        {{ partial('layout_partials/base_form', ['fields': generalForm, 'id': 'frmGeneral']) }}
        <div class="col-md-12" style="padding-bottom: 1em;">
            <hr/>
            <button class="btn btn-primary" id="reconfigureAct"
                    data-endpoint="/api/nebulacommander/service/reconfigure"
                    data-label="{{ lang._('Apply') }}"
                    data-error-title="{{ lang._('Error reconfiguring Nebula Commander') }}"
                    type="button"></button>
        </div>
    </div>
</div>
