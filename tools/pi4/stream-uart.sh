#!/bin/sh
# Forward a finite broker spool independently of its producer and authority pipe.
set -eu
if [ "$#" -ne 1 ]; then
    echo "Usage: sh stream-uart.sh BROKER.jsonl > /dev/ser1" >&2
    exit 2
fi
spool=$1
header=''
seen=0
while :; do
    if [ -r "$spool" ]; then
        line_number=0
        summary=''
        while IFS= read -r line; do
            line_number=$((line_number + 1))
            if [ "$line_number" -eq 1 ]; then
                case "$line" in
                    '{"type":"meta",'*)
                        if [ "$line" != "$header" ]; then
                            header=$line
                            seen=0
                        fi
                        # Terminate a console prompt or partial line before run identity.
                        printf '\n%s\n' "$line"
                        ;;
                    *) break ;;
                esac
            elif [ "$line_number" -gt "$seen" ]; then
                printf '%s\n' "$line"
            fi
            case "$line" in
                '{"type":"summary",'*)
                    summary=$line
                    break
                    ;;
            esac
        done < "$spool"
        # A reconnected reader can learn completion even after the broker exits.
        if [ -n "$summary" ] && [ "$line_number" -le "$seen" ]; then
            printf '%s\n' "$summary"
        fi
        if [ "$line_number" -gt "$seen" ]; then
            seen=$line_number
        fi
    fi
    sleep 1
done
