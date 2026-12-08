#!/bin/bash

#deactivate || echo ""
#source .venv/bin/activate

for d in `find database -maxdepth 1 -mindepth 1 -type d|cut -d'/' -f2`
do
    ( python bin/md.py $d ) && echo -n "." || echo -n "X"
done