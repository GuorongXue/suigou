#!/usr/bin/env bash
# 在仓库机(ccecslsdmpmgt01)上以 work 用户执行：bash run-all.sh [push-keys|init|all]
# 前置：本目录有 hosts.csv node-init.sh verify.sh；/opt/offline 已就绪（nginx 发布中）；jdk21.tar.gz 在 /opt/offline/jdk/
set -euo pipefail
cd "$(dirname "$0")"
STEP=${1:-all}
JDK_TGZ=$(ls /opt/offline/jdk/*jdk*21*.tar.gz 2>/dev/null | head -1)

hosts_rows() { grep -v '^\s*#' hosts.csv | grep -v '^\s*$'; }

## 生成 /etc/hosts 追加段
awk -F, '!/^\s*#/ && NF>=2 {print $1" "$2}' hosts.csv > hosts.append

if [[ $STEP == push-keys || $STEP == all ]]; then
  [[ -f ~/.ssh/id_ed25519 ]] || ssh-keygen -t ed25519 -N '' -f ~/.ssh/id_ed25519
  read -s -p "work 初始密码: " PW; echo
  while IFS=, read -r ip host role; do
    sshpass -p "$PW" ssh-copy-id -o StrictHostKeyChecking=no "work@$ip"
  done < <(hosts_rows)
  unset PW
  # 验证 sudo 免密，任何一台要密码就停下来先解决
  while IFS=, read -r ip host role; do
    ssh "work@$ip" 'sudo -n true' \
      || { echo "!! $ip sudo 需要密码，先配置 NOPASSWD 或改用 sudo -S"; exit 1; }
  done < <(hosts_rows)
fi

if [[ $STEP == init || $STEP == all ]]; then
  [[ -n ${JDK_TGZ:-} ]] || { echo "!! /opt/offline/jdk 下没有 JDK21 tar.gz"; exit 1; }
  while IFS=, read -r ip host role; do
    echo "===== init $ip ($host) ====="
    scp -q hosts.append node-init.sh "$JDK_TGZ" "work@$ip:/tmp/"
    ssh "work@$ip" "mv /tmp/$(basename "$JDK_TGZ") /tmp/jdk21.tar.gz; sudo hostnamectl set-hostname $host; sudo bash /tmp/node-init.sh"
  done < <(hosts_rows)
  bash verify.sh
fi
