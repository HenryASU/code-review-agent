from shop import fields


class Customer:
    id = fields.IntegerField()
    email = fields.CharField(max_length=254)
    display_name = fields.CharField(max_length=120)


class Order:
    id = fields.IntegerField()
    customer_id = fields.IntegerField()
    currency = fields.CharField(max_length=3)
    total_cents = fields.IntegerField()
    # Raw response from the payment provider, kept for reconciliation.
    provider_payload = fields.CharField(max_length=512)
    status = fields.CharField(max_length=16, default="pending")
