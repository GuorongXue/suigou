#!/usr/bin/env bash
# 全场验收：bash verify.sh（在仓库机以 work 执行）
# 硬指标：时差<1秒(E04)、nofile>=65536(§2.2)、THP=never、swap=0、java 21
set -uo pipefail
cd "$(dirname "$0")"
FAIL=0
while IFS=, read -r ip host role; do
  echo "===== $ip ($host / $role) ====="
  ssh -o ConnectTimeout=5 "work@$ip" '
    echo "hostname : $(hostname)"
    echo "java     : $(/opt/java/default/bin/java -version 2>&1 | head -1)"
    echo "chrony   : $(chronyc tracking 2>/dev/null | grep "System time" || echo NO-SYNC)"
    echo "selinux  : $(getenforce)"
    echo "thp      : $(cat /sys/kernel/mm/transparent_hugepage/enabled)"
    echo "swap     : $(swapon --show 2>/dev/null | wc -l)"
    echo "nofile   : $(ulimit -n)"
    rpm -q vim-enhanced zip chrony libicu >/dev/null && echo "pkg      : ok" || echo "pkg      : MISSING"
    getent hosts ccecslsdmpmgt01 >/dev/null && echo "hosts    : ok" || echo "hosts    : MISSING"
  ' || { echo "!! $ip 连接失败"; FAIL=1; }
done < <(grep -v '^\s*#' hosts.csv | grep -v '^\s*$')
[[ $FAIL -eq 0 ]] && echo "== verify 完成，请人工核对上方指标 ==" || echo "== 存在连接失败的节点 =="
