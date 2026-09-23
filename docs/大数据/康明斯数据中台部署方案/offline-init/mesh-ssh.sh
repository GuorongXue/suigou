#!/usr/bin/env bash
# mesh-ssh.sh — 生产级 SSH 全互通：每台自有密钥对、互换公钥（私钥不出本机）
# 在 MGT01 以 root 执行。前提：root→work@其他6台 已免密（否则沿途逐台问密码）。
# 幂等：重复执行安全（keygen 跳过已有钥匙，authorized_keys/known_hosts 去重合并）。
set -euo pipefail

PFX=192.168.248
IPS="46 47 48 49 50 51 52"
LOCAL=47                      # 本脚本运行所在机器（MGT01），走本地文件操作
WORKHOME=/home/work

rm -f /tmp/all_keys /tmp/kh.all   # 清掉早前尝试遗留的 root 属主文件，避免 scp 冲突
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

echo "== 1. 各机生成自己的密钥对 =="
for ip in $IPS; do
  if [[ $ip == "$LOCAL" ]]; then
    install -d -m 700 -o work -g work $WORKHOME/.ssh
    sudo -u work bash -c '[[ -f ~/.ssh/id_ed25519 ]] || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519 -C "work@$(hostname)"'
  else
    ssh work@$PFX.$ip '[[ -f ~/.ssh/id_ed25519 ]] || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519 -C "work@$(hostname)"'
  fi
done

echo "== 2. 收集 7 把公钥 =="
for ip in $IPS; do
  if [[ $ip == "$LOCAL" ]]; then
    cat $WORKHOME/.ssh/id_ed25519.pub > "$TMP/$ip.pub"
  else
    ssh work@$PFX.$ip 'cat ~/.ssh/id_ed25519.pub' > "$TMP/$ip.pub"
  fi
done
cat "$TMP"/*.pub > "$TMP/all_keys"
[[ $(wc -l < "$TMP/all_keys") -eq 7 ]] || { echo "!! 公钥数量不是 7，中止"; exit 1; }

echo "== 3. 收集主机指纹 =="
ssh-keyscan -T 3 $(for ip in $IPS; do printf '%s.%s ' "$PFX" "$ip"; done) > "$TMP/kh.all" 2>/dev/null

echo "== 4. 分发合并 authorized_keys / known_hosts =="
for ip in $IPS; do
  if [[ $ip == "$LOCAL" ]]; then
    cat "$TMP/all_keys" >> $WORKHOME/.ssh/authorized_keys
    # root 编排通道顺带打通（root→work@本机不再问密码）
    [[ -f /root/.ssh/id_ed25519.pub ]] && cat /root/.ssh/id_ed25519.pub >> $WORKHOME/.ssh/authorized_keys
    sort -u $WORKHOME/.ssh/authorized_keys -o $WORKHOME/.ssh/authorized_keys
    cat "$TMP/kh.all" >> $WORKHOME/.ssh/known_hosts
    sort -u $WORKHOME/.ssh/known_hosts -o $WORKHOME/.ssh/known_hosts
    chown -R work:work $WORKHOME/.ssh
    chmod 700 $WORKHOME/.ssh
    chmod 600 $WORKHOME/.ssh/authorized_keys
  else
    R="/tmp/mesh.$$.$RANDOM"
    ssh work@$PFX.$ip "mkdir -p $R"
    scp -q "$TMP/all_keys" "$TMP/kh.all" work@$PFX.$ip:$R/
    ssh work@$PFX.$ip "
      cat $R/all_keys >> ~/.ssh/authorized_keys &&
      sort -u ~/.ssh/authorized_keys -o ~/.ssh/authorized_keys &&
      cat $R/kh.all >> ~/.ssh/known_hosts &&
      sort -u ~/.ssh/known_hosts -o ~/.ssh/known_hosts &&
      chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys &&
      rm -rf $R"
  fi
  echo "  $PFX.$ip done"
done

echo "== 5. 验证 7x7 矩阵 =="
FAIL=0
for sip in $IPS; do
  echo "--- 从 $PFX.$sip 出发 ---"
  ssh work@$PFX.$sip "
    for dip in $IPS; do
      printf '  -> %s : ' \$dip
      ssh -o BatchMode=yes -o ConnectTimeout=3 work@$PFX.\$dip hostname 2>/dev/null || echo FAIL
    done" || FAIL=1
done
echo "== 完成：以上 49 项应全部输出主机名，出现 FAIL 的方向单独排查 =="
