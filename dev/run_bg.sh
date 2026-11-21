#!/bin/sh
# Label samples (check vs organizers' answers), then the synthetic corpus.
export LABEL_INPROCESS=1 LIGHT_WORKERS=2 LABEL_SKIP_MAP=/out/map_v1.json.gz
python /devtools/label.py /sample/commits /sample/tests.json /out/sample_labels_inproc.json
python /devtools/label.py /corpus/c1 /sample/tests.json /out/c1_labels.json
