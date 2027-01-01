import re
from unittest.mock import patch

from django.contrib import admin
from django.contrib.sites.models import Site

from cms.api import create_page, create_title
from cms.models import Page
from cms.test_utils.testcases import CMSTestCase
from cms.utils.urlutils import admin_reverse

from djangocms_link.admin import UNICODE_SPACE
from djangocms_link.models import Link
from tests.utils.models import ThirdPartyModel


class LinkEndpointTestCase(CMSTestCase):
    def setUp(self):
        from django.contrib.admin import site

        self.root_page = create_page(
            title="root",
            template="page.html",
            language="en",
        )
        create_title("fr", "racine", self.root_page)

        create_page(
            title="child 1",
            template="page.html",
            language="en",
            parent=self.root_page,
        )
        create_title("fr", "enfant 1", self.root_page.get_child_pages()[0])

        create_page(
            title="child 2",
            template="page.html",
            language="en",
            parent=self.root_page,
        )
        create_title("fr", "enfant 2", self.root_page.get_child_pages()[1])

        self.sibling = create_page(
            title="sibling",
            template="page.html",
            language="en",
        )
        create_title("fr", "frère", self.sibling)

        LinkAdmin = site._registry[Link]
        self.endpoint = admin_reverse(LinkAdmin.global_link_url_name)

    def tearDown(self):
        self.root_page.delete()
        self.sibling.delete()

    def test_api_endpoint(self):
        from djangocms_link import admin

        registered = admin.REGISTERED_ADMIN
        admin.REGISTERED_ADMIN = []
        for query_params in ("", "?app_label=1", "?language=fr"):
            with self.subTest(query_params=query_params):
                with self.login_user_context(self.get_superuser()):
                    response = self.client.get(self.endpoint + query_params)
                    self.assertEqual(response.status_code, 200)
                    data = response.json()

                self.assertIn("results", data)
                self.assertEqual(len(data["results"]), 1)
                self.assertIn("pagination", data)
                self.assertEqual(data["pagination"]["more"], False)
                pages = data["results"][0]
                self.assertEqual(pages["text"], "Pages")
                for page in pages["children"]:
                    self.assertIn("id", page)
                    self.assertIn("text", page)
                    self.assertIn("url", page)
                    _, pk = page["id"].split(":")
                    db_page = Page.objects.get(pk=pk)
                    try:
                        language = query_params.split("language=")[-1]
                        # No language specified? -> default to 'en'
                        language = "en" if language == query_params else language
                        expected = str(db_page.get_admin_content(language).title)
                    except AttributeError:
                        expected = str(db_page.get_title(language, fallback=True))
                    self.assertEqual(page["text"].strip(UNICODE_SPACE), expected)

                    # Check that the number of leading UNICODE_SPACE characters matches the page depth
                    leading_spaces = re.search(
                        f"[^{UNICODE_SPACE}]", page["text"]
                    ).start()
                    depth = getattr(db_page, "depth", db_page.node.depth)
                    self.assertEqual(
                        leading_spaces,
                        depth - 1,
                        f"Expected {depth - 1} leading UNICODE_SPACE chars, got {leading_spaces}",
                    )
        admin.REGISTERED_ADMIN = registered

    def test_filter(self):
        with self.login_user_context(self.get_superuser()):
            response = self.client.get(self.endpoint + "?term=child")
            self.assertEqual(response.status_code, 200)
            data = response.json()

        self.assertIn("results", data)
        self.assertEqual(len(data["results"]), 1)
        self.assertIn("pagination", data)
        self.assertEqual(data["pagination"]["more"], False)

        pages = data["results"][0]
        self.assertEqual(len(pages["children"]), 2)

    def test_filter_with_empty_result(self):
        with self.login_user_context(self.get_superuser()):
            response = self.client.get(self.endpoint + "?term=DJANGOCMS")
            self.assertEqual(response.status_code, 200)
            data = response.json()

        self.assertIn("results", data)
        self.assertEqual(len(data["results"]), 0)
        self.assertIn("pagination", data)
        self.assertEqual(data["pagination"]["more"], False)

    def test_language_selector_includes_requested_language_and_fallback(self):
        french_page = create_page(
            title="French only",
            template="page.html",
            language="fr",
        )
        english_page = create_page(
            title="English only",
            template="page.html",
            language="en",
        )
        french_url = french_page.get_absolute_url("fr")
        english_url = english_page.get_absolute_url("en")
        try:
            with self.login_user_context(self.get_superuser()):
                response = self.client.get(self.endpoint + "?language=fr")
                self.assertEqual(response.status_code, 200)
                data = response.json()
        finally:
            french_page.delete()
            english_page.delete()

        pages = data["results"][0]["children"]
        page_by_id = {page["id"]: page for page in pages}

        french_result = page_by_id[f"cms.page:{french_page.pk}"]
        english_result = page_by_id[f"cms.page:{english_page.pk}"]
        self.assertEqual(french_result["text"], "French only")
        self.assertEqual(french_result["url"], french_url)
        self.assertEqual(english_result["text"], "English only")
        self.assertEqual(english_result["url"], english_url)

    def test_site_selector(self):
        with self.login_user_context(self.get_superuser()):
            response = self.client.get(self.endpoint + "?app_label=2")
            self.assertEqual(response.status_code, 200)
            data = response.json()

        self.assertIn("results", data)
        self.assertEqual(len(data["results"]), 0)
        self.assertIn("pagination", data)
        self.assertEqual(data["pagination"]["more"], False)

    def test_get_reference(self):
        with self.login_user_context(self.get_superuser()):
            response = self.client.get(self.endpoint + "?g=cms.page:1")
            self.assertEqual(response.status_code, 200)
            data = response.json()

        self.assertIn("id", data)
        self.assertIn("text", data)
        self.assertIn("url", data)
        self.assertEqual(data["id"], "cms.page:1")
        self.assertEqual(data["text"], "root")
        self.assertEqual(data["url"], self.root_page.get_absolute_url())

    def test_page_reference_without_permissions(self):
        reference = f"cms.page:{self.root_page.pk}"
        with self.login_user_context(self.get_staff_user_with_no_permissions()):
            response = self.client.get(self.endpoint, {"g": reference})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], reference)

    def test_get_reference_different_language(self):
        with self.login_user_context(self.get_superuser()):
            response = self.client.get(f"{self.endpoint}?g=cms.page:1&language=fr")
            self.assertEqual(response.status_code, 200)
            data = response.json()

        self.assertIn("id", data)
        self.assertIn("text", data)
        self.assertIn("url", data)
        self.assertEqual(data["id"], "cms.page:1")
        self.assertEqual(data["text"], "racine")
        self.assertEqual(data["url"], self.root_page.get_absolute_url("fr"))

    def test_outdated_reference(self):
        with self.login_user_context(self.get_superuser()):
            response = self.client.get(self.endpoint + "?g=cms.page:0")
            self.assertEqual(response.status_code, 200)
            data = response.json()

        self.assertIn("error", data)
        self.assertEqual(data["error"], "Page matching query does not exist.")


class LinkEndpointThirdPartyTestCase(CMSTestCase):
    def setUp(self):
        LinkAdmin = admin.site._registry[Link]
        self.endpoint = admin_reverse(LinkAdmin.global_link_url_name)

        self.second_site = Site.objects.create(
            domain="second",
            name="second",
        )

        self.items = (
            ThirdPartyModel.objects.create(name="First", path="/first", site_id=1),
            ThirdPartyModel.objects.create(
                name="Second", path="/second", site=self.second_site
            ),
            ThirdPartyModel.objects.create(name="django CMS", path="/django-cms"),
            ThirdPartyModel.objects.create(
                name="django CMS rocks", path="/django-cms-2"
            ),
        )

    def test_auto_config(self):
        from djangocms_link.admin import REGISTERED_ADMIN
        from tests.utils.admin import ThirdPartyAdmin

        for registered_admin in REGISTERED_ADMIN:
            if isinstance(registered_admin, ThirdPartyAdmin):
                break
        else:
            self.assertFail("ThirdPartyAdmin not found in REGISTERED_ADMIN")

    def test_api_endpoint(self):
        for query_params in ("", "?app_label=1"):
            with self.subTest(query_params=query_params):
                with self.login_user_context(self.get_superuser()):
                    response = self.client.get(self.endpoint + query_params)
                    self.assertEqual(response.status_code, 200)
                    data = response.json()

                self.assertIn("results", data)
                self.assertEqual(len(data["results"]), 1)
                self.assertIn("pagination", data)
                self.assertEqual(data["pagination"]["more"], False)
                destinations = data["results"][0]
                self.assertEqual(destinations["text"], "Third party models")
                for destination in destinations["children"]:
                    self.assertIn("id", destination)
                    self.assertIn("text", destination)
                    self.assertIn("url", destination)
                    _, pk = destination["id"].split(":")
                    db_obj = ThirdPartyModel.objects.get(pk=pk)
                    self.assertEqual(destination["text"], str(db_obj))

    def test_filter(self):
        with self.login_user_context(self.get_superuser()):
            response = self.client.get(self.endpoint + "?term=CMS")
            self.assertEqual(response.status_code, 200)
            data = response.json()

        self.assertIn("results", data)
        self.assertEqual(len(data["results"]), 1)
        self.assertIn("pagination", data)
        self.assertEqual(data["pagination"]["more"], False)

        pages = data["results"][0]
        self.assertEqual(len(pages["children"]), 2)

    def test_site_selector(self):
        for site_id in (1, 2):
            with self.subTest(site_id=site_id):
                with self.login_user_context(self.get_superuser()):
                    response = self.client.get(self.endpoint + f"?app_label={site_id}")
                    self.assertEqual(response.status_code, 200)
                    data = response.json()

                self.assertIn("results", data)
                self.assertEqual(len(data["results"]), 1)
                self.assertIn("pagination", data)
                self.assertEqual(data["pagination"]["more"], False)
                destinations = data["results"][0]
                self.assertEqual(destinations["text"], "Third party models")
                # One site-specific item, two all-sites items
                self.assertEqual(len(destinations["children"]), 3)

                # Specific site item
                if site_id == 1:
                    self.assertIn(
                        {
                            "id": "utils.thirdpartymodel:1",
                            "text": "First",
                            "url": "/first",
                            "verbose_name": ThirdPartyModel._meta.verbose_name.capitalize(),
                        },
                        destinations["children"],
                    )
                else:
                    self.assertIn(
                        {
                            "id": "utils.thirdpartymodel:2",
                            "text": "Second",
                            "url": "/second",
                            "verbose_name": ThirdPartyModel._meta.verbose_name.capitalize(),
                        },
                        destinations["children"],
                    )
                # All-sites items
                self.assertIn(
                    {
                        "id": "utils.thirdpartymodel:3",
                        "text": "django CMS",
                        "url": "/django-cms",
                        "verbose_name": ThirdPartyModel._meta.verbose_name.capitalize(),
                    },
                    destinations["children"],
                )
                self.assertIn(
                    {
                        "id": "utils.thirdpartymodel:4",
                        "text": "django CMS rocks",
                        "url": "/django-cms-2",
                        "verbose_name": ThirdPartyModel._meta.verbose_name.capitalize(),
                    },
                    destinations["children"],
                )

    def test_get_reference(self):
        with self.login_user_context(self.get_superuser()):
            response = self.client.get(self.endpoint + "?g=utils.thirdpartymodel:1")
            self.assertEqual(response.status_code, 200)
            data = response.json()

        self.assertIn("id", data)
        self.assertIn("text", data)
        self.assertIn("url", data)
        self.assertEqual(data["id"], "utils.thirdpartymodel:1")
        self.assertEqual(data["text"], "First")
        self.assertEqual(data["url"], self.items[0].get_absolute_url())

    def test_reference_without_model_permission(self):
        reference = f"utils.thirdpartymodel:{self.items[0].pk}"
        with self.login_user_context(self.get_staff_user_with_no_permissions()):
            with patch.object(admin.site._registry[ThirdPartyModel], "get_queryset") as queryset:
                response = self.client.get(self.endpoint, {"g": reference})
                queryset.assert_not_called()
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {})

    def test_reference_with_model_permission_only(self):
        reference = f"utils.thirdpartymodel:{self.items[0].pk}"
        user = self.get_staff_user_with_no_permissions()
        user.user_permissions.add(self.get_permission("view_thirdpartymodel"))
        model_admin = admin.site._registry[ThirdPartyModel]
        with self.login_user_context(user):
            with patch.object(model_admin, "has_view_permission", wraps=model_admin.has_view_permission) as check:
                response = self.client.get(self.endpoint, {"g": reference})
                check.assert_called_once_with(response.wsgi_request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], reference)

    def test_unregistered_model_reference(self):
        with patch.dict(admin.site._registry):
            admin.site.unregister(ThirdPartyModel)
            with self.login_user_context(self.get_staff_user_with_no_permissions()):
                response = self.client.get(self.endpoint, {"g": f"utils.thirdpartymodel:{self.items[0].pk}"})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {})

    def test_pagination(self):
        from djangocms_link.admin import AdminUrlsView

        old_pagination = AdminUrlsView.paginate_by
        try:
            AdminUrlsView.paginate_by = 1
            with self.login_user_context(self.get_superuser()):
                response = self.client.get(self.endpoint + "?page=1")
                self.assertEqual(response.status_code, 200)
                data = response.json()
        finally:
            AdminUrlsView.paginate_by = old_pagination

        self.assertIn("results", data)
        self.assertEqual(len(data["results"]), 1)
        self.assertIn("pagination", data)
        self.assertEqual(data["pagination"]["more"], True)

        destinations = data["results"][0]
        self.assertEqual(destinations["text"], "Third party models")
        self.assertEqual(len(destinations["children"]), 1)

    def test_multi_queryset_pagination_stops_after_page_limit(self):
        from djangocms_link.admin import AdminUrlsView

        class TrackingIterable:
            def __init__(self):
                self.iterated = 0

            def __iter__(self):
                for item in self.items:
                    self.iterated += 1
                    yield item

        first_qs = TrackingIterable()
        first_qs.items = self.items
        second_qs = TrackingIterable()
        second_qs.items = self.items
        view = AdminUrlsView()
        view.request = None
        view.paginate_by = 1
        view.kwargs = {"page": 1}
        view.has_perm = lambda request, obj=None: True

        objects = view.get_paginated_multi_qs([first_qs, second_qs])

        self.assertEqual(objects, list(self.items[:2]))
        self.assertEqual(first_qs.iterated, 2)
        self.assertEqual(second_qs.iterated, 0)

    def test_invalid_page_number(self):
        with self.login_user_context(self.get_superuser()):
            response = self.client.get(self.endpoint + "?page=999")
            self.assertEqual(response.status_code, 404)

    def test_missing_permissions(self):
        with self.login_user_context(self.get_staff_user_with_no_permissions()):
            response = self.client.get(self.endpoint)
            self.assertEqual(response.status_code, 200)
            data = response.json()

        # Empty results as the user has no permissions
        self.assertEqual(data, {"results": [], "pagination": {"more": False}})


class LinkEndpointMultiModelTestCase(CMSTestCase):
    def setUp(self):
        LinkAdmin = admin.site._registry[Link]

        self.endpoint = admin_reverse(LinkAdmin.global_link_url_name)
        self.root_page = create_page(
            title="root",
            template="page.html",
            language="en",
        )
        self.items = (
            ThirdPartyModel.objects.create(name="First", path="/first"),
            ThirdPartyModel.objects.create(name="Second", path="/second"),
        )

    def test_api_endpoint(self):
        with self.login_user_context(self.get_superuser()):
            response = self.client.get(self.endpoint)
            self.assertEqual(response.status_code, 200)
            data = response.json()

        self.assertIn("results", data)
        self.assertIn("pagination", data)
        self.assertEqual(data["pagination"]["more"], False)

        # Two optgroups:
        # 1. Pages (always first)
        # 2. Third party models
        self.assertEqual(len(data["results"]), 2)
        self.assertEqual(data["results"][0]["text"], "Pages")
        self.assertEqual(data["results"][1]["text"], "Third party models")

    def test_filter_omits_models_without_matches(self):
        for term, heading in (("root", "Pages"), ("First", "Third party models")):
            with self.subTest(term=term):
                with self.login_user_context(self.get_superuser()):
                    response = self.client.get(self.endpoint, {"term": term})

                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertEqual([group["text"] for group in data["results"]], [heading])
                self.assertEqual(len(data["results"][0]["children"]), 1)
                self.assertFalse(data["pagination"]["more"])

    def test_omits_models_without_usable_links(self):
        ThirdPartyModel.objects.update(path="")

        with self.login_user_context(self.get_superuser()):
            response = self.client.get(self.endpoint)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([group["text"] for group in data["results"]], ["Pages"])
        self.assertEqual(len(data["results"][0]["children"]), 1)
        self.assertFalse(data["pagination"]["more"])

    def test_empty_results_when_matches_have_no_usable_links(self):
        ThirdPartyModel.objects.update(path="")

        with self.login_user_context(self.get_superuser()):
            response = self.client.get(self.endpoint, {"term": "First"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"results": [], "pagination": {"more": False}})
