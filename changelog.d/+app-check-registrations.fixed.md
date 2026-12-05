Scoped skills now pass the authentication middleware check when the app has registered `AuthMiddleware`. The check still reports missing middleware in staging and production.

  Reactive block and derivation checks now consistently use the dependency index registered with `app.set_contract_check_data("reactive_index", index)`.
