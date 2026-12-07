/*
 * Copyright (C) 2015 Spreadtrum Communications Inc.
 *
 * Authors	:
 * Dong Xiang <dong.xiang@spreadtrum.com>
 *
 * This software is licensed under the terms of the GNU General Public
 * License version 2, as published by the Free Software Foundation, and
 * may be copied, distributed, and modified under those terms.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 */

#include <linux/inetdevice.h>
#include "sprdwl.h"
#include "cfg80211.h"
#include "work.h"
#include "rx_msg.h"
#include "tx_msg.h"
#include "wl_intf.h"
#ifdef DFS_MASTER
#include "11h.h"
#endif

struct sprdwl_work *sprdwl_alloc_work(int len)
{
	struct sprdwl_work *sprdwl_work;
	int size = sizeof(*sprdwl_work) + len;

	sprdwl_work = kzalloc(size, GFP_ATOMIC);
	if (sprdwl_work) {
		INIT_LIST_HEAD(&sprdwl_work->list);
		sprdwl_work->len = len;
	}

	return sprdwl_work;
}

static struct sprdwl_work *sprdwl_get_work(struct sprdwl_priv *priv)
{
	struct sprdwl_work *sprdwl_work = NULL;

	spin_lock_bh(&priv->work_lock);
	if (!list_empty(&priv->work_list)) {
		sprdwl_work = list_first_entry(&priv->work_list,
					       struct sprdwl_work, list);
		list_del(&sprdwl_work->list);
		if (sprdwl_work->vif)
			refcount_inc(&sprdwl_work->vif->ref);
	}
	spin_unlock_bh(&priv->work_lock);

	return sprdwl_work;
}

static void sprdwl_notify_ipv4(struct sprdwl_vif *vif)
{
	const struct in_ifaddr *ifa;
	struct in_device *in_dev;
	__be32 address = 0;

	if (READ_ONCE(vif->sm_state) != SPRDWL_CONNECTED)
		return;

	/* Read the current address when the work runs, after any DHCP change. */
	rcu_read_lock();
	in_dev = __in_dev_get_rcu(vif->ndev);
	ifa = in_dev ? rcu_dereference(in_dev->ifa_list) : NULL;
	if (ifa)
		address = ifa->ifa_local;
	rcu_read_unlock();

	if (address)
		sprdwl_notify_ip(vif->priv, vif->ctx_id, SPRDWL_IPV4, (u8 *)&address);
}

#define SPRDWL_RX_MODE_MULTICAST	1

static void sprdwl_do_work(struct work_struct *work)
{
	struct sprdwl_work *sprdwl_work;
	struct sprdwl_reg_mgmt *reg_mgmt;
	struct sprdwl_mc_filter *filter;
	struct sprdwl_tdls_work *tdls;
	struct sprdwl_assert_info *assert_info;
	struct sprdwl_vif *vif;
	struct sprdwl_ba_event_data *ba_data;
	struct sprdwl_priv *priv = container_of(work, struct sprdwl_priv, work);

	while (1) {
		sprdwl_work = sprdwl_get_work(priv);
		if (!sprdwl_work)
			return;

		vif = sprdwl_work->vif;
		if (vif)
			wl_ndev_log(L_DBG, vif->ndev, "process delayed work: %d\n",
				sprdwl_work->id);

		switch (sprdwl_work->id) {
		case SPRDWL_WORK_REG_MGMT:
			reg_mgmt = (struct sprdwl_reg_mgmt *)sprdwl_work->data;
			sprdwl_register_frame(priv, vif->ctx_id,
					      reg_mgmt->type,
					      reg_mgmt->reg ? 1 : 0);
			break;
		case SPRDWL_WORK_DEAUTH:
		case SPRDWL_WORK_DISASSOC:
			cfg80211_rx_unprot_mlme_mgmt(vif->ndev,
						     sprdwl_work->data,
						     sprdwl_work->len);
			break;
		case SPRDWL_WORK_MC_FILTER:
			filter = (void *)sprdwl_work->data;
			sprdwl_set_mc_filter(priv, vif->ctx_id,
					     SPRDWL_RX_MODE_MULTICAST,
					     filter->count, (u8 *)filter->addresses);
			break;
		case SPRDWL_WORK_NOTIFY_IP:
			sprdwl_notify_ip(priv, vif->ctx_id, SPRDWL_IPV6,
					 sprdwl_work->data);
			break;
		case SPRDWL_WORK_NOTIFY_IPV4:
			sprdwl_notify_ipv4(vif);
			break;
		case SPRDWL_WORK_BA_MGMT:
			ba_data = (struct sprdwl_ba_event_data *)sprdwl_work->data;
			sprdwl_send_ba_mgmt(priv, vif->ctx_id,
					    &ba_data->addba_rsp,
					    sizeof(ba_data->addba_rsp));
			sprdwl_active_ba_node(ba_data->ba_entry, ba_data->sta_lut_index,
					      ba_data->addba_rsp.tid);
			break;
		case SPRDWL_WORK_ADDBA:
			sprdwl_tx_send_addba(vif, sprdwl_work->data,
				sprdwl_work->len);
			break;
		case SPRDWL_WORK_DELBA:
			sprdwl_tx_send_delba(vif, sprdwl_work->data,
				sprdwl_work->len);
			break;
		case SPRDWL_ASSERT:
			assert_info = (struct sprdwl_assert_info *)(sprdwl_work->data);
			wlan_set_assert(vif->priv, vif->ctx_id, assert_info->cmd_id, assert_info->reason);
			break;
		case SPRDWL_HANG_RECEIVED:
			sprdwl_send_hang_received_cmd(vif->priv, vif->ctx_id);
			break;
		case SPRDWL_POP_MBUF:
			sprdwl_handle_pop_list(sprdwl_work->data);
			break;
		case SPRDWL_TDLS_CMD:
			tdls = (struct sprdwl_tdls_work *)sprdwl_work->data;
			sprdwl_tdls_oper(vif->priv, tdls->vif_ctx_id,
					 tdls->peer, tdls->oper);
			break;
		case SPRDWL_SEND_CLOSE:
			sprdwl_close_fw(vif->priv, vif->ctx_id, *(sprdwl_work->data));
			break;
#ifdef DFS_MASTER
		case SPRDWL_WORK_DFS:
			sprdwl_send_dfs_cmd(vif, sprdwl_work->data,
							sprdwl_work->len);
			break;
#endif
		case SPRDWL_CMD_TX_DATA:
			sprdwl_send_data2cmd(vif->priv, vif->ctx_id,
					sprdwl_work->data, sprdwl_work->len);
			break;
		case SPRDWL_WORK_FW_PWR_DOWN:
			sprdwl_fw_power_down_ack(vif->priv, vif->ctx_id);
			break;
		case SPRDWL_WORK_HOST_WAKEUP_FW:
			sprdwl_cmd_host_wakeup_fw(vif->priv, vif->ctx_id);
			break;
		case SPRDWL_WORK_VOWIFI_DATA_PROTECTION:
			sprdwl_send_vowifi_data_prot(vif->priv, vif->ctx_id,
						     sprdwl_work->data,
						     sprdwl_work->len);
			break;
		default:
			wl_ndev_log(L_DBG, vif->ndev, "Unknown delayed work: %d\n",
				   sprdwl_work->id);
			break;
		}

		sprdwl_put_vif(vif);
		kfree(sprdwl_work);
	}
}

void sprdwl_queue_work(struct sprdwl_priv *priv,
		       struct sprdwl_work *sprdwl_work)
{
	spin_lock_bh(&priv->work_lock);
	if (sprdwl_work->vif && sprdwl_work->vif->removing) {
		spin_unlock_bh(&priv->work_lock);
		kfree(sprdwl_work);
		return;
	}
	list_add_tail(&sprdwl_work->list, &priv->work_list);
	queue_work(priv->common_workq, &priv->work);
	spin_unlock_bh(&priv->work_lock);
}

void sprdwl_queue_ipv4_notify(struct sprdwl_vif *vif)
{
	struct sprdwl_work *work = sprdwl_alloc_work(0);

	if (!work)
		return;

	/* The firmware forgets its ARP offload address on (re)association. */
	work->vif = vif;
	work->id = SPRDWL_WORK_NOTIFY_IPV4;
	sprdwl_queue_work(vif->priv, work);
}

void sprdwl_cancel_vif_work(struct sprdwl_priv *priv, struct sprdwl_vif *vif)
{
	struct sprdwl_work *sprdwl_work, *pos;

	spin_lock_bh(&priv->work_lock);
	vif->removing = true;
	list_for_each_entry_safe(sprdwl_work, pos, &priv->work_list, list) {
		if (vif == sprdwl_work->vif) {
			list_del(&sprdwl_work->list);
			kfree(sprdwl_work);
		}
	}
	spin_unlock_bh(&priv->work_lock);
}

int sprdwl_init_work(struct sprdwl_priv *priv)
{
	spin_lock_init(&priv->work_lock);
	INIT_LIST_HEAD(&priv->work_list);
	INIT_WORK(&priv->work, sprdwl_do_work);

	priv->common_workq = alloc_ordered_workqueue("sprdwl_work",
				WQ_HIGHPRI | WQ_CPU_INTENSIVE |
				WQ_MEM_RECLAIM);
	if (!priv->common_workq) {
		wl_err("%s sprdwl_work create failed\n", __func__);
		return -ENOMEM;
	}
	return 0;
}

void sprdwl_deinit_work(struct sprdwl_priv *priv)
{
	struct sprdwl_work *sprdwl_work, *pos;

	cancel_work_sync(&priv->work);

	list_for_each_entry_safe(sprdwl_work, pos, &priv->work_list, list) {
		list_del(&sprdwl_work->list);
		kfree(sprdwl_work);
	}

	flush_workqueue(priv->common_workq);
	destroy_workqueue(priv->common_workq);
}
