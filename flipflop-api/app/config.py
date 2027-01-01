import os
from urllib.parse import urlsplit, urlunsplit
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # Normal local DEV gets continuous catalogue refresh after the source
    # migration; customer-testing and production remain opt-in/off by default.
    commercial_reconciliation_enabled: bool | None = None
    database_url: str = "postgresql+asyncpg://flipper:flipper@127.0.0.1:5432/pcflipper"
    sync_database_url: str = "postgresql://flipper:flipper@127.0.0.1:5432/pcflipper"
    # Optional acceleration cache. Leave blank when Redis is not installed;
    # sold-comps pricing continues to use its database-backed path.
    redis_url: str = ""

    anthropic_api_key: str = ""
    openrouter_api_key: str = ""
    openrouter_primary_model: str = "google/gemma-4-31b-it:free"
    # Central model selection order. Ollama's URL is supplied per runtime
    # (dev gateway vs production tunnel); never hard-code its port here.
    llm_primary_provider: str = "ollama"
    llm_primary_model: str = "qwen3.5:4b"
    llm_secondary_provider: str = "openrouter-free"
    llm_secondary_model: str = "google/gemma-4-31b-it:free"
    llm_tertiary_provider: str = "openrouter"
    # Special value: resolve the cheapest currently available paid model
    # from OpenRouter's public model catalogue.
    llm_tertiary_model: str = "auto:cheapest"
    # Keep local DEV inference on Ollama. Production can retain its configured
    # provider chain; callers may explicitly override this setting per runtime.
    llm_local_only: bool | None = None
    # Environment-specific Ollama gateway. Set to the DEV or PROD priority
    # endpoint in each runtime; never infer a direct engine/default port here.
    ollama_base_url: str = ""
    ollama_model: str = "qwen3.5:4b"
    # Optional DEV-only text extraction model; never changes shared/production tiers.
    dev_cpk_ollama_model: str = ""
    scrapingbee_api_key: str = ""  # For eBay sold comps scraping

    ebay_app_id: str = ""
    ebay_client_secret: str = ""
    # "production" | "sandbox"
    ebay_environment: str = "production"
    # Separate sandbox credentials for testing the listing/publish flow without
    # touching production (which is used for sourcing real listings).
    ebay_sandbox_app_id: str = ""
    ebay_sandbox_client_secret: str = ""
    ebay_sandbox_oauth_user_token: str = ""
    # Long-lived (~18 month) refresh token — used to silently mint fresh
    # 2-hour access tokens without repeating the browser sign-in flow.
    ebay_sandbox_refresh_token: str = ""
    # Sandbox Business Policy IDs (Payment/Return/Fulfillment) — required by
    # the Inventory API's createOffer call. Created once via the Account API.
    ebay_sandbox_payment_policy_id: str = ""
    ebay_sandbox_return_policy_id: str = ""
    ebay_sandbox_fulfillment_policy_id: str = ""

    # Which environment the listing/publish flow actually posts to —
    # "sandbox" (testing only) or "production" (live, real listing).
    # Everything below this line mirrors the sandbox_* fields above but for
    # production, so credentials/token/policies switch together with this.
    # Production is the live operating mode. Sandbox must be selected
    # explicitly for testing so a missing deployment env var cannot silently
    # send listing/draft creation to the wrong eBay account.
    ebay_listing_environment: str = "production"
    ebay_production_oauth_user_token: str = ""
    ebay_production_refresh_token: str = ""
    ebay_production_payment_policy_id: str = ""
    ebay_production_return_policy_id: str = ""
    ebay_production_fulfillment_policy_id: str = ""
    # Use official eBay API as primary path; scraper is fallback.
    ebay_use_api: bool = True
    ebay_proxy_url: str = ""
    outbound_proxy_url: str = ""
    ebay_delay_min_seconds: float = 4.0
    ebay_delay_max_seconds: float = 10.0
    ebay_block_cooldown_seconds: float = 45.0
    ebay_block_circuit_breaker_threshold: int = 4
    ebay_block_circuit_breaker_cooldown_minutes: int = 45
    ebay_playwright_state_path: str = "data/ebay_playwright_state.json"
    browser_cdp_url: str = ""
    ebay_verification_token: str = ""
    # Public HTTPS callback URL that eBay is configured to call for deletion notifications.
    # Example: https://your-domain.tld/api/ebay/marketplace-account-deletion
    ebay_notification_endpoint: str = ""
    # Single-seller store: unlike ebay_app_id/client_secret (app-level client
    # credentials, used for read-only Browse/search calls), listing writes
    # (create/end/republish) need a seller-authorized OAuth token, which eBay
    # only issues via a one-time 3-legged OAuth consent flow. No consent UI
    # exists yet — set this manually (and refresh it periodically) until one
    # is built. Background jobs that need it degrade gracefully when it's blank.
    ebay_seller_access_token: str = ""
    # eBay's OAuth quirk: the "redirect_uri" param in the authorize URL is
    # actually the RuName (a string identifier) you register for your app in
    # the eBay Developer Portal, not a literal callback URL — the portal maps
    # it to your real callback URL (ebay_oauth_callback_url below) server-side.
    ebay_ru_name: str = ""
    ebay_oauth_callback_url: str = "http://localhost:8000/api/ebay/oauth/callback"
    # Optional dedicated key material for encrypting OAuth tokens at rest.
    # When omitted, the eBay client secret is used so existing deployments
    # gain encryption without introducing another unmanaged production secret.
    ebay_token_encryption_key: str = ""
    ebay_reselling_enabled: bool = True
    # Amazon Selling Partner API. These values must live in the API service's
    # environment, never in NEXT_PUBLIC_* variables or browser code.
    amazon_sp_api_client_id: str = ""
    amazon_sp_api_client_secret: str = ""
    amazon_sp_api_refresh_token: str = ""
    amazon_sp_api_seller_id: str = ""
    amazon_sp_api_marketplace_id: str = "A1F83G8C2ARO7P"  # Amazon UK
    amazon_sp_api_environment: str = "production"

    # Google Merchant Center v1 Merchant API. A service account is used for
    # this single-business integration; API keys are not accepted by Google.
    # Keep the service-account file in the runtime secret store, outside git.
    google_merchant_account_id: str = ""
    google_merchant_data_source_id: str = ""
    google_merchant_service_account_file: str = ""
    google_merchant_service_account_json: str = ""
    google_merchant_feed_label: str = "GB"
    google_merchant_content_language: str = "en"
    google_merchant_store_url: str = "https://www.theflipflop.shop"
    google_merchant_writes_enabled: bool = False
    amazon_sp_api_endpoint: str = "https://sellingpartnerapi-eu.amazon.com"
    amazon_sp_api_sandbox_endpoint: str = "https://sandbox.sellingpartnerapi-eu.amazon.com"
    amazon_sp_api_product_type: str = "COMPUTER"
    ebay_message_poll_interval_seconds: int = 300
    ebay_sales_poll_interval_seconds: int = 300
    ebay_walkaway_margin_pct: float = 0.15
    # Set to 0.0 when eBay is running a fee promotion (e.g. private sellers pay 0%)
    ebay_final_value_fee_pct: float = 0.127
    flipflop_logo_path: str = "public/flipflop-logo.png"
    merkandi_api_key: str = ""

    stability_api_key: str = ""
    image_gen_provider: str = "pollinations"

    # Meshy text-to-3D (component_3d_asset family-bucket generation pipeline —
    # see app/services/meshy_generation.py). Empty by default; the service
    # no-ops with a clear error until this is set, same convention as
    # anthropic_api_key etc.
    meshy_api_key: str = ""
    # Optional Hermes workflow receiver for curated-build generation.
    hermes_curated_build_webhook_url: str = ""
    hermes_curated_build_callback_url: str = ""

    # Parcel2Go courier quotes (app/services/parcel2go_courier.py) — used by
    # the build sell page to quote real tracked-delivery cost from a build's
    # package weight/dimensions, so the asking price can bake in accurate
    # shipping instead of a hand-guessed flat rate. OAuth2 client_credentials
    # grant; create credentials at parcel2go.com/myaccount/api (sandbox) or
    # the production account equivalent.
    parcel2go_client_id: str = ""
    parcel2go_client_secret: str = ""
    # Set only after configuring the matching webhook secret in Parcel2Go.
    parcel2go_webhook_secret: str = ""
    # "sandbox" (default, no real charges) | "production"
    parcel2go_environment: str = "sandbox"

    # Figural price-only shipping-insurance quotes. These legacy environment
    # variable names already hold the Figural API key and secret in this app.
    # The pre-sale flow only calls /v2/parcel/get_price.
    secursus_api_identifier: str = ""
    secursus_api_secret_key: str = ""
    # Must remain false until the production account and PC-shipment use are
    # approved by the insurer. Quote calls remain available with this off.
    secursus_live_parcel_creation_enabled: bool = False
    # Seller's own collection address — used as every booking's
    # CollectionAddress (where the courier picks up from) and as the
    # Parcel2Go order's CustomerDetails. Constant across all shipments,
    # unlike the buyer's DeliveryAddress which comes from the real eBay
    # order and differs every time.
    seller_forename: str = ""
    seller_surname: str = ""
    seller_email: str = ""
    seller_phone: str = ""
    seller_address_property: str = ""
    seller_address_street: str = ""
    seller_address_town: str = ""
    seller_address_county: str = ""
    seller_address_postcode: str = ""
    seller_address_country_iso: str = "GBR"

    # Destination used to verify time-sensitive case-supplier promises. Amazon
    # and Overclockers availability is postcode-specific; a Prime badge alone
    # is not sufficient evidence of next-day delivery.
    case_catalogue_delivery_postcode: str = "TW12 1JQ"

    scrape_delay_min: float = 2.0
    scrape_delay_max: float = 5.0
    max_concurrent_scrapers: int = 8
    source_retry_delay_minutes: int = 8
    source_retry_max_terms: int = 20

    flip_scan_interval_minutes: int = 60
    parts_update_interval_hours: int = 24
    estimation_interval_hours: int = 24
    compliant_ingestion_manifest_path: str = "config/compliant_sources.json"
    compliant_ingestion_interval_hours: int = 6

    # Full frozen-priority queue content sourcing. Candidates still require
    # owner approval before Meshy generation or publishing.
    case_content_sourcing_enabled: bool = True
    case_content_sourcing_interval_minutes: int = 30
    case_content_sourcing_batch_size: int = 100
    case_content_sourcing_concurrency: int = 2
    case_content_request_delay_seconds: float = 0.4
    amazon_case_bestsellers_interval_hours: int = 24

    max_concurrent_flips: int = 1
    # A separate OS thread watches this timeout, so it still protects the
    # queue if the asyncio event loop itself stops scheduling work.
    queue_stall_watchdog_seconds: int = 960
    queue_stall_watchdog_poll_seconds: int = 60
    auto_buy_autonomous: bool = False
    auto_buy_daily_limit: int = 3

    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    reddit_user_agent: str = "FlipFlop/1.0 PC deal scanner (by /u/flipflop_bot)"

    ntfy_topic: str = ""
    ram_watch_enabled: bool = True
    ram_watch_threshold_gbp: float = 240.0   # DDR5 RAM
    ram_watch_ddr4_threshold_gbp: float = 55.0
    ram_watch_cpu_threshold_gbp: float = 100.0
    ram_watch_mobo_threshold_gbp: float = 70.0
    ram_watch_gpu_threshold_gbp: float = 200.0

    frontend_url: str = "http://localhost:4313"
    # Admin UI destination for backend-owned browser flows such as eBay OAuth.
    # Kept separate from the public storefront URL used by customer-facing links.
    admin_frontend_url: str = ""
    admin_api_key: str = ""

    # Comma-separated list of origins allowed to call this API in dev/CORS.
    cors_allowed_origins: str = "http://localhost:4312,http://localhost:4313"

    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_publishable_key: str = ""

    smtp_host: str = ""
    smtp_user: str = ""
    smtp_pass: str = ""
    smtp_from: str = "noreply@flipflop.co.uk"
    # In development, every outbound email is redirected here so real
    # customer addresses are never contacted while testing email flows.
    email_sandbox_recipient: str = ""

    # Email monitor (IMAP)
    imap_host: str = ""
    imap_user: str = ""
    imap_pass: str = ""
    imap_folder: str = "INBOX"
    email_monitor_enabled: bool = False
    email_monitor_interval_seconds: int = 300  # 5 minutes

    # Auth
    secret_key: str = "dev-secret-key-change-in-production"  # MUST be set via environment in production
    # Previous application key is read-only compatibility for tokens and
    # encrypted values created before an intentional SECRET_KEY rotation.
    secret_key_previous: str = ""
    # Admin JWTs use a dedicated key so enabling admin sessions does not reuse
    # the customer/portal signing key or its licence-encryption dependency.
    admin_jwt_secret: str = ""
    # Opt-in credential for the DEV Playbook read connector. It opens only the
    # reads listed in app/routes/admin_auth.py and is refused outside DEV.
    admin_read_token: str = ""
    # Local admin impersonation is disabled unless a developer explicitly
    # opts in for a throwaway local environment.
    dev_loopback_admin_auth: bool = False
    jwt_algorithm: str = "HS256"
    jwt_expiration_hours: int = 168  # 1 week

    # OAuth2 - Google
    google_client_id: str = ""
    google_custom_search_api_key: str = ""
    google_custom_search_engine_id: str = ""
    serper_api_key: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:3000/auth/callback"

    # OAuth2 - GitHub
    github_client_id: str = ""
    github_client_secret: str = ""
    github_redirect_uri: str = "http://localhost:3000/auth/callback"

    # "dev" clears search_telemetry on every startup so figures start fresh.
    # "production" preserves history across restarts.
    app_env: str = "dev"
    # Production storefront API mode: serve catalogue, auth, orders and
    # payments without starting ingestion, browser, scheduler or LLM workers.
    # Those remain on the GPU workstation and publish completed results to the
    # production database through the worker integration path.
    web_only: bool = False
    # Allow the web tier to persist scan submissions for a separate
    # Gem Radar worker to consume. This does not start any background work.
    external_gem_radar_worker_enabled: bool = False
    # Where the external Gem Radar queue workers run; the API's health asks it
    # because those workers heartbeat in that process, not in this one.
    gem_radar_standalone_url: str = "http://127.0.0.1:18000"

    class Config:
        env_file = (".env", ".env.local")
        extra = "ignore"

    @model_validator(mode="before")
    @classmethod
    def default_commercial_reconciliation_for_dev(cls, values):
        """Enable the existing maintenance loop in local DEV, never implicitly in production."""
        if not isinstance(values, dict) or values.get("commercial_reconciliation_enabled") is not None:
            return values
        app_env = str(values.get("app_env") or os.getenv("APP_ENV") or "dev").strip().casefold()
        runtime_env = str(values.get("flipflop_runtime_env") or
            os.getenv("FLIPFLOP_RUNTIME_ENV") or "").strip().casefold()
        values["commercial_reconciliation_enabled"] = app_env == "dev" and runtime_env in {"", "development"}
        return values

    @model_validator(mode="after")
    def use_development_ollama_priority(self):
        """Keep local DEV inference on its reserved gateway priority port."""
        if str(self.app_env or "").strip().casefold() != "dev" or not self.ollama_base_url:
            return self
        try:
            parsed = urlsplit(self.ollama_base_url)
            port = parsed.port
        except ValueError:
            return self
        if parsed.hostname and parsed.hostname.casefold() in {"localhost", "127.0.0.1"} and port == 11434:
            host = parsed.hostname
            self.ollama_base_url = urlunsplit((parsed.scheme, f"{host}:11435", parsed.path,
                parsed.query, parsed.fragment))
        return self

    @model_validator(mode="after")
    def default_local_only_llm_for_dev(self):
        if self.llm_local_only is None:
            self.llm_local_only = str(self.app_env or "").strip().casefold() in {
                "dev", "development", "test", "testing",
            }
        return self

    @model_validator(mode="after")
    def require_customer_jwt_secret_in_production(self):
        """Fail closed outside local/test environments rather than use the public dev key."""
        app_env = str(self.app_env or "").strip().casefold()
        if app_env not in {"dev", "development", "test", "testing"}:
            configured_secret = self.secret_key.strip()
            if len(configured_secret) < 32 or configured_secret == "dev-secret-key-change-in-production":
                raise ValueError("SECRET_KEY must be configured with at least 32 characters outside dev/test")
        return self

    @field_validator("ebay_environment", "ebay_listing_environment", "parcel2go_environment", mode="before")
    @classmethod
    def normalize_environment(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value


@lru_cache
def get_settings() -> Settings:
    if os.getenv("APP_ENV", "").strip().casefold() in {"test", "testing"}:
        return Settings(_env_file=None)
    return Settings()
