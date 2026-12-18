.PHONY: demo run test evaluate data serve approvals approve web-data

demo:
	python3 -m frostline.cli demo

demo-gate:
	python3 -m frostline.cli demo-gate

run:
	python3 -m frostline.cli run

evaluate:
	python3 evaluate.py
	python3 scripts/benchmark_json.py

web-data:
	python3 scripts/benchmark_json.py

test:
	python3 -m unittest discover -s tests -v

data:
	python3 fetch_data.py

serve:
	python3 -m http.server 8000 --directory web

approvals:
	python3 -m frostline.cli approvals

approve:
	python3 -m frostline.cli approve $(ID)
