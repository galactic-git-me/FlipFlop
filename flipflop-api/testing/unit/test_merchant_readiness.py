"""Offline contracts for the storefront/Google submission boundary."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.services.google_merchant_api import product_input_for_build, GoogleMerchantError


class MerchantReadinessTests(unittest.TestCase):
    def setUp(self):
        self.build = SimpleNamespace(id=5, status='listed', ebay_price=3066.70,
            generated_title='PROMETHEUS', generated_description='<p>Tested PC 🎮</p>',
            hero_photo_url='https://theflipflop.shop/api/uploads/manual_builds/5/photo.png',
            photos=[], ebay_condition='NEW_OTHER')
        self.settings = SimpleNamespace(google_merchant_store_url='https://theflipflop.shop',
            google_merchant_content_language='en', google_merchant_feed_label='GB')

    def attributes(self):
        return product_input_for_build(self.build, 2, self.settings)[0]['productAttributes']

    def test_saved_longer_return_window_and_postage_are_shared(self):
        from app.services.customer_commitments import returns_summary
        from app.services.product_faqs import selected_faqs
        text = returns_summary(SimpleNamespace(return_days=30))
        self.assertIn('within 30 days after delivery', text)
        self.assertNotIn('within 14 days after delivery', text)
        self.assertIn('return postage', text)
        faq = selected_faqs(5, ['returns'], {'returns': 'Free returns for everyone'}, return_days=30)[0]
        self.assertEqual(faq['answer'], text)

    def test_asset_discovery_uses_the_configured_mount(self):
        import tempfile
        from unittest.mock import patch
        from app.services.build_asset_paths import build_assets_root
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'BUILD_ASSETS_DIR': folder}):
            self.assertEqual(build_assets_root(), Path(folder).resolve())

    def test_partial_policy_save_cannot_erase_other_sections(self):
        from app.services.storefront_policies import PolicySet, save_policies
        with self.assertRaisesRegex(ValueError, 'Missing policy types'):
            save_policies(PolicySet(policies={}))

    def test_listing_refresh_replaces_stale_policy_without_duplicating(self):
        from app.services.customer_commitments import refresh_listing_policy
        build = SimpleNamespace(return_days=30)
        old = '<p>Exact PC</p><section data-flipflop-customer-policy="true"><p>28 days and free postage</p></section>'
        result = refresh_listing_policy(old, build)
        self.assertNotIn('28 days', result)
        self.assertEqual(result.count('data-flipflop-customer-policy'), 1)
        self.assertIn('within 30 days after delivery', result)

    def test_public_hardware_spec_does_not_include_procurement_details(self):
        from app.services.public_product_data import public_build_spec
        private = {'components': [{'name': 'Ryzen 7', 'slot': 'cpu', 'price_paid': 195, 'source': 'supplier', 'listing_url': 'private-record'}]}
        self.assertEqual(public_build_spec(private), {'components': [{'name': 'Ryzen 7', 'slot': 'cpu'}]})

    def test_open_box_is_not_mapped_to_new(self):
        self.assertEqual(self.attributes()['condition'], 'USED')

    def test_canonical_purchasable_route_and_free_only(self):
        attrs = self.attributes()
        self.assertEqual(attrs['link'], 'https://theflipflop.shop/ready-to-ship/2')
        self.assertIn('Shopping_ads', attrs['excludedDestinations'])
        self.assertEqual(attrs['brand'], 'FlipFlop')
        self.assertEqual(attrs['googleProductCategory'], 'Electronics > Computers > Desktop Computers')

    def test_description_has_no_emoji_and_fits_utf16_limit(self):
        self.build.generated_description = '<p>' + 'A🎮' * 4000 + '</p>'
        text = self.attributes()['description']
        self.assertNotIn('🎮', text)
        self.assertLessEqual(len(text.encode('utf-16-le')) // 2, 5000)

    def test_genuinely_new_and_refurbished_remain_distinct(self):
        for source, expected in [('NEW', 'NEW'), ('NEW_OTHER', 'USED'), ('OPEN_BOX', 'USED'), ('USED_EXCELLENT', 'USED'), ('SELLER_REFURBISHED', 'REFURBISHED')]:
            self.build.ebay_condition = source
            self.assertEqual(self.attributes()['condition'], expected)

    def test_unknown_condition_fails_closed(self):
        self.build.ebay_condition = 'LIKE_NEW_UNVERIFIED'
        with self.assertRaises(GoogleMerchantError):
            self.attributes()


if __name__ == '__main__':
    unittest.main()
