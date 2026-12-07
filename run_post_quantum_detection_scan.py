#!/usr/bin/env python
"""
Run post-quantum detection scan

Start a scan with the Lightning scan profile (Security Posture)
on all web targets, optionally filtered by target labels.
API targets are skipped, as Lightning scans are not supported on them.
Targets with a turned off scanning agent are skipped and listed at the end.

Requires a Snyk API & Web (Probely) API key. It is asked when the script
runs ("API Token:"), or it can be defined in the jwt_token variable below.

Setup:

    # Optional: run it inside a virtual environment
    python -m venv venv
    source venv/bin/activate

    # Install the dependencies
    pip install -r requirements.txt

    # When done, leave the virtual environment
    deactivate

Examples:

    # Scan all web targets
    python run_post_quantum_detection_scan.py

    # Scan web targets labeled "Production"
    python run_post_quantum_detection_scan.py --label Production

    # Scan web targets labeled "Production" or "PCI-DSS"
    python run_post_quantum_detection_scan.py --label Production --label PCI-DSS

    # Start the scans in bulk requests (50 targets per request)
    python run_post_quantum_detection_scan.py --bulk --label Production

Example output:

    $ python run_post_quantum_detection_scan.py --label Production
    API Token:eyJfakefakefakeJ9.eyJfakefakefake0.fakefakefakeQ
    Starting lightning scan on 3 web target(s)
    Started scan on [4WkPdN8sYbVe] (Customer Portal) https://portal.example.com/
    Error: {'error': 'A scan is already in progress for this target.'} => [7Hq2LmXz9RtP] (Corporate Website) https://www.example.com/
    Started scan on [9FjR3uTcGmQa] (Online Store) https://shop.example.com/
    Started 2 of 3 scan(s)

    Not possible to start a scan on 1 target(s) due to turned off scanning agent:
      [5ZxB2nKvHyLs] (HR Intranet) https://intranet.example.com/ - scanning agent: internal-agent-01
    Done.

"""
import argparse
from urllib.parse import urljoin
import requests

# Define the JWT or it will be asked when you run the script
jwt_token = None

api_base_url = 'https://api.probely.com'

scan_profile = 'lightning'

# The API returns at most 100 items per page
page_length = 100

bulk_size = 50

# Lightning scans are only supported on web targets ("single"), not on API targets
target_type = 'single'

finished_scan_statuses = ['canceled', 'completed', 'completed_with_errors', 'failed']


def get_all_pages(endpoint, headers, params=None):
    params = dict(params or {})
    params['length'] = page_length
    page = 1
    results = []

    while True:
        params['page'] = page
        response = requests.get(endpoint, headers=headers, params=params)
        assert response.status_code == 200, response.json()

        data = response.json()
        results.extend(data['results'])

        if page >= data.get('page_total', 1):
            break
        page += 1

    return results


def get_label_ids(label_names, headers):
    labels_endpoint = urljoin(api_base_url, "labels/targets/")
    labels = get_all_pages(labels_endpoint, headers)

    label_ids = []
    missing_labels = []

    for label_name in label_names:
        matches = [
            label["id"]
            for label in labels
            if label["name"].lower() == label_name.lower() or label["id"] == label_name
        ]
        if len(matches) == 0:
            missing_labels.append(label_name)
        label_ids.extend(matches)

    return label_ids, missing_labels


def describe_target(target):
    return "[{}] ({}) {}".format(target["id"], target["site"]["name"], target["site"]["url"])


def is_agent_offline(target):
    scanning_agent = target.get("scanning_agent")
    return scanning_agent is not None and not scanning_agent.get("online")


def has_running_scan(target):
    running_scan = target.get("running_scan")
    return running_scan is not None and running_scan.get("status") not in finished_scan_statuses


def get_error(response):
    try:
        return response.json()
    except ValueError:
        return "HTTP {}".format(response.status_code)


def get_bulk_target_errors(error):
    target_errors = {}
    if isinstance(error, dict):
        for item in error.get("targets", []):
            if isinstance(item, dict):
                target_errors.update(item)
    return target_errors


def start_scans(targets, headers):
    scan_now_endpoint = urljoin(api_base_url, "targets/{target_id}/scan_now/")
    started = 0

    for target in targets:
        try:
            response = requests.post(
                scan_now_endpoint.format(target_id=target["id"]),
                headers=headers,
                json={"scan_profile": scan_profile},
            )
        except requests.RequestException as e:
            print("Error: {} => {}".format(e, describe_target(target)))
            continue

        if response.status_code == 200:
            started += 1
            print("Started scan on {}".format(describe_target(target)))
        else:
            print("Error: {} => {}".format(get_error(response), describe_target(target)))

    return started


def start_scans_bulk(targets, headers):
    bulk_start_endpoint = urljoin(api_base_url, "scans/bulk/start/")
    started = 0

    pending = []
    for target in targets:
        if has_running_scan(target):
            print("Skipped: A scan is already running => {}".format(describe_target(target)))
        else:
            pending.append(target)

    for i in range(0, len(pending), bulk_size):
        batch = pending[i:i + bulk_size]

        # On a 400 listing failed targets, retry the batch without them
        while len(batch) > 0:
            try:
                response = requests.post(
                    bulk_start_endpoint,
                    headers=headers,
                    json={
                        "targets": [{"id": target["id"]} for target in batch],
                        "overrides": {"scan_profile": scan_profile},
                    },
                )
            except requests.RequestException as e:
                for target in batch:
                    print("Error: {} => {}".format(e, describe_target(target)))
                break

            if response.status_code == 200:
                started += len(batch)
                for target in batch:
                    print("Started scan on {}".format(describe_target(target)))
                break

            error = get_error(response)
            target_errors = get_bulk_target_errors(error)
            failed = [target for target in batch if target["id"] in target_errors]

            if response.status_code != 400 or len(failed) == 0:
                for target in batch:
                    print("Error: {} => {}".format(error, describe_target(target)))
                break

            for target in failed:
                print("Error: {} => {}".format(target_errors[target["id"]], describe_target(target)))
            batch = [target for target in batch if target["id"] not in target_errors]

    return started


def main():

    parser = argparse.ArgumentParser(formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument('-l', '--label', help='Target label name (or ID) to filter web targets. Can be used multiple times.\n--label Production --label PCI-DSS: web targets with label "Production" or "PCI-DSS"', action='append', default=[], required=False)
    parser.add_argument('--bulk', help='Start scans in bulk requests of {} targets, instead of one request per target.\nTargets with a scan already running are skipped.'.format(bulk_size), action='store_true', required=False)
    args = parser.parse_args()

    if jwt_token is None:
        token = input("API Token:")
    else:
        token = jwt_token

    if token is None or token == '':
        print('Error: JWT is required')
        return
    headers = {'Authorization': "JWT {}".format(token)}

    params = {'exclude': 'custom_api_parameters', 'type': target_type}

    if len(args.label) > 0:
        label_ids, missing_labels = get_label_ids(args.label, headers)
        if len(missing_labels) > 0:
            print("Error: Label(s) not found: {}".format(", ".join(missing_labels)))
            return
        params['label'] = label_ids

    targets_endpoint = urljoin(api_base_url, "targets/")
    targets = get_all_pages(targets_endpoint, headers, params)

    if len(targets) == 0:
        print("No web targets found")
        return

    agent_offline_targets = [target for target in targets if is_agent_offline(target)]
    targets = [target for target in targets if not is_agent_offline(target)]

    print("Starting {} scan on {} web target(s)".format(scan_profile, len(targets)))

    if args.bulk:
        started = start_scans_bulk(targets, headers)
    else:
        started = start_scans(targets, headers)

    print("Started {} of {} scan(s)".format(started, len(targets)))

    if len(agent_offline_targets) > 0:
        print("\nNot possible to start a scan on {} target(s) due to turned off scanning agent:".format(len(agent_offline_targets)))
        for target in agent_offline_targets:
            print("  {} - scanning agent: {}".format(describe_target(target), target["scanning_agent"].get("name")))

if __name__ == '__main__':
    main()
    print("Done.")
