# ATLAS

Trace the potential impact of a service interruption across a fictional application. Each service lists its direct dependencies. A breadth-first traversal finds affected consumers and handles cycles.

## Run locally

Use Python 3.9 or newer. Download the repository and run this command from its directory.

```sh
python3 demo.py
```

## Sample output

```text
orders-db -> orders-api
orders-db -> analytics
orders-db -> orders-api -> checkout
orders-db -> orders-api -> checkout -> storefront
Potentially affected services: 4
```

Edit `sample.json` and rerun to explore a different scenario. Compare the initial output with the example above before changing the data.

This standalone portfolio example uses fictional data and the Python standard library. It makes no network calls and requires no AWS credentials. It illustrates a small part of the project and does not perform a live assessment.

Karim Yaghi · [Portfolio](https://karimyaghi.com)
