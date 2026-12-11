# Build a service from one use case

Build a catalog lookup that can run directly from Python and through HTTP. The example
keeps product data in a dictionary so you can see the assembly without starting a
database. In a real service, the handler can use a repository or provider registered
under the same dependency name.

## 1. Install the HTTP adapter

Use a Python version supported by the framework release in your lockfile. For this
example, install the framework with its FastAPI extra and the HTTP test client.

```sh
python -m pip install "sincpro-framework[fastapi]" httpx
```

## 2. Register the operation

Save the following blocks, in order, as `catalog_service.py`. The DTO defines public
input, the response defines what a caller receives, and the Feature owns the lookup.
The price uses integer minor units. The dictionary is a dependency of the catalog
context, so a test or deployment can replace it at composition time.

```python
from sincpro_framework import DataTransferObject, Feature, ReadOnly, UseFramework
from sincpro_framework.entrypoints import FastApiGateway
from sincpro_framework.entrypoints.entrypoint.decorators import rest


class QueryProduct(ReadOnly):
    sku: str


class ProductPrice(DataTransferObject):
    sku: str
    price_minor: int
    currency: str


catalog = UseFramework("catalog", log_after_execution=False)
catalog.add_dependency("prices", {"P-100": 1250})


@catalog.feature(QueryProduct)
@rest.get("/products/{sku}/price")
class ReadProductPrice(Feature):
    prices: dict[str, int]

    def execute(self, dto: QueryProduct) -> ProductPrice:
        return ProductPrice(sku=dto.sku, price_minor=self.prices[dto.sku], currency="USD")


assert catalog(QueryProduct(sku="P-100"), ProductPrice) == ProductPrice(
    sku="P-100", price_minor=1250, currency="USD"
)
```

The decorator declares the HTTP binding. The assertion still calls the Feature
through the bus as Python code. The example supplies one known SKU. An application
that supports arbitrary lookups should define and test its missing-product error.

## 3. Publish and inspect the surface

The gateway mounts the catalog under its default context prefix. Verify both the actual
request and the discovery output so a route binding error is detected independently
of a business lookup error.

```python
from fastapi.testclient import TestClient


app = FastApiGateway([catalog]).app()
path = "/catalog/products/P-100/price"

with TestClient(app) as client:
    response = client.get(path)
    assert response.status_code == 200
    assert response.json() == {"sku": "P-100", "price_minor": 1250, "currency": "USD"}

    document = client.get("/openapi.json").json()
    assert "get" in document["paths"]["/catalog/products/{sku}/price"]
```

Start the app using `uvicorn catalog_service:app`, then call it:

```sh
curl http://127.0.0.1:8000/catalog/products/P-100/price
```

This is a local training endpoint with no access policy. Before publishing a protected
operation, configure an identity provider and declare authorization on the Feature.
For a write, choose its transaction, failure and retry behavior before adding a second
transport.

- Follow [execution](../core/execution.md) to see how calls are dispatched.
- Follow the [billing repository guide](../core/persistence/guide.md) to store business records.
- Use [FastAPI](fastapi.md) for gateway profiles and custom route handling.
- Use [authentication](../application_components/identity/README.md) and
  [deployment checks](../application_components/operate.md) when preparing a service to run.
