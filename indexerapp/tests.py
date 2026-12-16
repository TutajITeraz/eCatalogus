import csv
import json
import os
import tempfile
from io import StringIO
from uuid import uuid4
from unittest.mock import patch

from django.apps import apps
from django.db import IntegrityError, models, transaction
from django.contrib import admin
from django.contrib.admin.widgets import RelatedFieldWidgetWrapper
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import NoReverseMatch, reverse
from dal import autocomplete

from etlapp.model_categories import get_sync_model_names
from etlapp.services import _serialize_instance
from etlapp.uuid_utils import build_deterministic_sync_uuid
from indexerapp.ai_tools import get_all_manuscript_names
from indexerapp.models import AttributeDebate, Bibliography, Ceremony, Binding, BindingComponents, BindingDecorationTypes, BindingMaterials, BindingStyles, BindingTypes, Calendar, Characteristics, Clla, Codicology, Condition, Content, ContentFunctions, Contributors, Day, Decoration, DecorationCharacteristics, DecorationColours, DecorationSubjects, DecorationTechniques, DecorationTypes, EditionContent, FeastRanks, Formulas, Genre, Hands, Image, Layer, Layouts, LiturgicalGenres, MSProjects, ManuscriptBibliography, ManuscriptBindingComponents, ManuscriptBindingDecorations, ManuscriptBindingMaterials, ManuscriptGenres, ManuscriptHands, ManuscriptMusicNotations, ManuscriptWatermarks, Manuscripts, MassHour, MusicNotationNames, Origins, Places, Projects, Provenance, Quires, RiteNames, ScriptNames, SeasonMonth, Sections, Subjects, TextStandarization, TimeReference, Traditions, Type, Watermarks, Week, Colours
from indexerapp.models import AIQuery, DeletedRecord, ImproveOurDataEntry
from indexerapp import ai_tools_common
from indexerapp.signals import ensure_env_superuser
from indexerapp.zotero_service import import_zotero_items, list_zotero_collection_items
from indexerapp.views import get_obj_dictionary
from indexerapp.csv_import import CONTENT as CONTENT_IMPORT_SPEC


class EnvSuperuserBootstrapTests(TestCase):
	def test_ensure_env_superuser_creates_missing_superuser(self):
		with patch.dict(
			'os.environ',
			{
				'DJANGO_SUPERUSER_USERNAME': 'env-admin',
				'DJANGO_SUPERUSER_EMAIL': 'env-admin@example.com',
				'DJANGO_SUPERUSER_PASSWORD': 'Secret123!pass',
			},
			clear=False,
		):
			changed = ensure_env_superuser()

		user_model = get_user_model()
		user = user_model.objects.get(username='env-admin')
		self.assertTrue(changed)
		self.assertTrue(user.is_superuser)
		self.assertTrue(user.is_staff)
		self.assertEqual(user.email, 'env-admin@example.com')
		self.assertTrue(user.check_password('Secret123!pass'))

	def test_ensure_env_superuser_repairs_existing_user_flags_and_password(self):
		user_model = get_user_model()
		user = user_model.objects.create_user(
			username='env-admin',
			email='old@example.com',
			password='old-pass',
		)
		user.is_staff = False
		user.is_superuser = False
		user.save(update_fields=['is_staff', 'is_superuser'])

		with patch.dict(
			'os.environ',
			{
				'DJANGO_SUPERUSER_USERNAME': 'env-admin',
				'DJANGO_SUPERUSER_EMAIL': 'new@example.com',
				'DJANGO_SUPERUSER_PASSWORD': 'NewSecret123!',
			},
			clear=False,
		):
			changed = ensure_env_superuser()

		user.refresh_from_db()
		self.assertTrue(changed)
		self.assertTrue(user.is_superuser)
		self.assertTrue(user.is_staff)
		self.assertEqual(user.email, 'new@example.com')
		self.assertTrue(user.check_password('NewSecret123!'))


class AdminUUIDVisibilityTests(TestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_superuser(
			username='uuid-admin',
			email='uuid-admin@example.com',
			password='Secret123!pass',
		)
		self.client.force_login(self.user)

	def test_content_admin_exposes_uuid(self):
		content_admin = admin.site._registry[Content]
		self.assertIn('uuid', tuple(content_admin.list_display))
		self.assertIn('uuid', tuple(content_admin.readonly_fields))

	def test_manuscripts_admin_keeps_uuid_visible(self):
		manuscripts_admin = admin.site._registry[Manuscripts]
		self.assertIn('uuid', tuple(manuscripts_admin.list_display))
		self.assertIn('uuid', tuple(manuscripts_admin.readonly_fields))

	def test_layout_admin_form_uses_uuid_for_manuscript_field(self):
		request = RequestFactory().get('/admin/')
		request.user = AnonymousUser()
		layouts_admin = admin.site._registry[Layouts]
		form_class = layouts_admin.get_form(request)

		self.assertEqual(form_class.base_fields['manuscript_uuid'].to_field_name, 'uuid')

	def test_content_admin_form_uses_uuid_for_formula_field(self):
		request = RequestFactory().get('/admin/')
		request.user = AnonymousUser()
		content_admin = admin.site._registry[Content]
		form_class = content_admin.get_form(request)

		self.assertEqual(form_class.base_fields['formula_uuid'].to_field_name, 'uuid')

	def test_content_admin_form_uses_select2_widget_for_function_fields(self):
		request = RequestFactory().get('/admin/')
		request.user = AnonymousUser()
		content_admin = admin.site._registry[Content]
		form_class = content_admin.get_form(request)

		function_widget = form_class.base_fields['function_uuid'].widget
		subfunction_widget = form_class.base_fields['subfunction_uuid'].widget

		self.assertIsInstance(function_widget, RelatedFieldWidgetWrapper)
		self.assertIsInstance(subfunction_widget, RelatedFieldWidgetWrapper)
		self.assertIsInstance(function_widget.widget, autocomplete.ListSelect2)
		self.assertIsInstance(subfunction_widget.widget, autocomplete.ListSelect2)
		self.assertEqual(function_widget.widget.url, '/content-functions-autocomplete/')
		self.assertEqual(subfunction_widget.widget.url, '/content-functions-autocomplete/')

	def test_manuscripts_admin_form_uses_generic_time_reference_widget(self):
		request = RequestFactory().get('/admin/')
		request.user = AnonymousUser()
		manuscripts_admin = admin.site._registry[Manuscripts]
		form_class = manuscripts_admin.get_form(request)

		dating_widget = form_class.base_fields['dating_uuid'].widget
		binding_date_widget = form_class.base_fields['binding_date_uuid'].widget

		self.assertIsInstance(dating_widget, RelatedFieldWidgetWrapper)
		self.assertIsInstance(binding_date_widget, RelatedFieldWidgetWrapper)
		self.assertIsInstance(dating_widget.widget, autocomplete.ListSelect2)
		self.assertIsInstance(binding_date_widget.widget, autocomplete.ListSelect2)
		self.assertEqual(dating_widget.widget.url, '/time-reference-autocomplete/')
		self.assertEqual(binding_date_widget.widget.url, '/time-reference-autocomplete/')

	def test_projects_admin_changelist_links_use_uuid(self):
		project = Projects.objects.create(name='UUID admin project')

		response = self.client.get(reverse('admin:indexerapp_projects_changelist'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(
			response,
			reverse('admin:indexerapp_projects_change', args=(str(project.uuid),)),
		)

	def test_projects_admin_change_view_accepts_uuid(self):
		project = Projects.objects.create(name='UUID change view project')

		response = self.client.get(reverse('admin:indexerapp_projects_change', args=(str(project.uuid),)))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'UUID change view project')

	def test_attribute_debate_admin_uses_multiline_text_widget(self):
		request = RequestFactory().get('/admin/')
		request.user = AnonymousUser()
		debate_admin = admin.site._registry[AttributeDebate]
		form_class = debate_admin.get_form(request)

		self.assertEqual(form_class.base_fields['text'].widget.__class__.__name__, 'Textarea')

	def test_attribute_debate_admin_exposes_linked_object_actions(self):
		manuscript = Manuscripts.objects.create(name='Debate actions manuscript', display_as_main=True)
		bibliography = Bibliography.objects.create(title='Debate actions bibliography')
		debate = AttributeDebate.objects.create(
			content_type=ContentType.objects.get_for_model(Manuscripts),
			object_uuid=manuscript.uuid,
			bibliography=bibliography,
			field_name='name',
			text='Debate with links',
		)

		response = self.client.get(reverse('admin:indexerapp_attributedebate_change', args=(str(debate.uuid),)))

		self.assertEqual(response.status_code, 200)
		self.assertContains(
			response,
			reverse('admin:indexerapp_manuscripts_change', args=(str(manuscript.uuid),)),
		)
		self.assertContains(response, 'Linked object actions')
		self.assertContains(
			response,
			reverse('admin:indexerapp_attributedebate_delete', args=(str(debate.uuid),)),
		)

	def test_attribute_debate_admin_change_view_tolerates_non_uuid_content_type(self):
		bibliography = Bibliography.objects.create(title='Legacy debate bibliography')
		debate = AttributeDebate.objects.create(
			content_type=ContentType.objects.get_for_model(get_user_model()),
			object_uuid='12345678-1234-5678-1234-567812345678',
			bibliography=bibliography,
			field_name='username',
			text='Legacy debate target',
		)

		response = self.client.get(reverse('admin:indexerapp_attributedebate_change', args=(str(debate.uuid),)))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Legacy debate target')

	def test_custom_debate_links_prefer_debate_uuid(self):
		manuscript = Manuscripts.objects.create(name='Debate link manuscript', display_as_main=True)
		bibliography = Bibliography.objects.create(title='Debate link bibliography')
		debate = AttributeDebate.objects.create(
			content_type=ContentType.objects.get_for_model(Manuscripts),
			object_uuid=manuscript.uuid,
			bibliography=bibliography,
			field_name='name',
			text='Debate link text',
		)

		manuscript_admin = admin.site._registry[Manuscripts]
		links = manuscript_admin.get_debate(manuscript, 'name')

		self.assertTrue(links)
		self.assertIn(str(debate.uuid), links[0])
		self.assertNotIn(f'/{debate.pk}/change/', links[0])

	def test_codicology_admin_change_view_accepts_uuid_to_field(self):
		manuscript = Manuscripts.objects.create(name='UUID codicology manuscript', display_as_main=True)
		codicology = Codicology.objects.create(manuscript_uuid=manuscript)

		response = self.client.get(
			reverse('admin:indexerapp_codicology_change', args=(str(codicology.uuid),)),
			{'_to_field': 'uuid', '_popup': '1'},
		)

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Change codicology')
		self.assertContains(response, 'name="_to_field" value="uuid"', html=False)

	def test_manuscript_watermarks_add_view_accepts_uuid_to_field(self):
		manuscript = Manuscripts.objects.create(name='UUID watermark manuscript', display_as_main=True)

		response = self.client.get(
			reverse('admin:indexerapp_manuscriptwatermarks_add'),
			{'_to_field': 'uuid', '_popup': '1', 'manuscript': str(manuscript.uuid)},
		)

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Add manuscript watermarks')
		self.assertContains(response, 'name="_to_field" value="uuid"', html=False)


class MainInfoAjaxViewTests(TestCase):
	def test_main_info_ajax_view_returns_user_info(self):
		user = get_user_model().objects.create_user(username='testuser', password='testpass')
		self.client.login(username='testuser', password='testpass')
		
		response = self.client.get(reverse('main_info'))
		
		self.assertEqual(response.status_code, 200)
		data = response.json()
		self.assertEqual(data['username'], 'testuser')
		self.assertIn('groups', data)
		self.assertIn('is_superuser', data)
		self.assertIn('is_staff', data)
		self.assertIn('import_permissions', data)
		self.assertIn('edit_mode', data)


class ZoteroImportServiceTests(TestCase):
	def setUp(self):
		self.manuscript = Manuscripts.objects.create(name='Zotero import manuscript', display_as_main=True)

	@patch('indexerapp.zotero_service.get_zotero_client')
	def test_import_zotero_items_creates_bibliography_and_relation_once(self, get_zotero_client_mock):
		class FakeZoteroClient:
			def item(self, key):
				return {
					'data': {
						'key': key,
						'itemType': 'book',
						'title': 'Graduale testowe',
						'shortTitle': 'Grad',
						'date': '2024',
						'creators': [
							{'firstName': 'Jan', 'lastName': 'Kowalski'},
						],
					},
				}

		get_zotero_client_mock.return_value = FakeZoteroClient()

		first_summary = import_zotero_items(
			str(self.manuscript.uuid),
			[{'key': 'ABCD1234', 'hierarchy': 3}],
		)
		second_summary = import_zotero_items(
			str(self.manuscript.uuid),
			[{'key': 'ABCD1234', 'hierarchy': 3}],
		)

		self.assertEqual(first_summary['bibliography_created'], 1)
		self.assertEqual(first_summary['links_created'], 1)
		self.assertEqual(second_summary['bibliography_created'], 0)
		self.assertEqual(second_summary['links_created'], 0)
		self.assertEqual(second_summary['links_existing'], 1)
		self.assertEqual(Bibliography.objects.count(), 1)
		self.assertEqual(ManuscriptBibliography.objects.count(), 1)

		bibliography = Bibliography.objects.get()
		self.assertEqual(bibliography.zotero_id, 'ABCD1234')
		self.assertEqual(bibliography.shortname, 'Grad')
		self.assertEqual(bibliography.hierarchy, 3)

	@patch('indexerapp.zotero_service.get_zotero_client')
	def test_list_zotero_collection_items_flattens_nested_subcollections(self, get_zotero_client_mock):
		class FakeZoteroClient:
			def everything(self, payload):
				return payload

			def collection_items_top(self, key):
				mapping = {
					'ROOTCOLL': [
						{'data': {'key': 'ITEM0001', 'itemType': 'book', 'title': 'Root item', 'creators': [], 'date': '2021'}},
					],
					'SUBCOLL': [
						{'data': {'key': 'ITEM0002', 'itemType': 'journalArticle', 'title': 'Nested item', 'creators': [], 'date': '2022'}},
					],
				}
				return mapping.get(key, [])

			def collections_sub(self, key):
				if key == 'ROOTCOLL':
					return [{'data': {'key': 'SUBCOLL'}}]
				return []

		get_zotero_client_mock.return_value = FakeZoteroClient()

		items = list_zotero_collection_items('ROOTCOLL', current_hierarchy=1)

		self.assertEqual(len(items), 2)
		self.assertEqual({item['key'] for item in items}, {'ITEM0001', 'ITEM0002'})


class AdminZoteroImporterTests(TestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_superuser(
			username='zotero-admin',
			email='zotero-admin@example.com',
			password='Secret123!pass',
		)
		self.client.force_login(self.user)

	def test_admin_index_contains_zotero_importer_link(self):
		response = self.client.get(reverse('admin:index'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, reverse('admin:indexerapp_bibliography_zotero_importer'))

	@patch('indexerapp.admin.list_zotero_nodes')
	def test_zotero_tree_endpoint_returns_nodes(self, list_zotero_nodes_mock):
		list_zotero_nodes_mock.return_value = [
			{
				'node_type': 'collection',
				'key': 'COLL1234',
				'label': 'Top collection',
				'hierarchy': 1,
				'has_children': True,
			}
		]

		response = self.client.get(reverse('admin:indexerapp_bibliography_zotero_importer_tree'))

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['nodes'][0]['key'], 'COLL1234')

	@patch('indexerapp.admin.import_zotero_items')
	def test_zotero_import_endpoint_returns_summary(self, import_zotero_items_mock):
		manuscript = Manuscripts.objects.create(name='Admin Zotero manuscript', display_as_main=True)
		import_zotero_items_mock.return_value = {
			'bibliography_created': 1,
			'bibliography_updated': 0,
			'links_created': 1,
			'links_existing': 0,
			'items': [],
		}

		response = self.client.post(
			reverse('admin:indexerapp_bibliography_zotero_importer_import'),
			data=json.dumps(
				{
					'manuscript_uuid': str(manuscript.uuid),
					'selected_items': [{'key': 'ABCD1234', 'hierarchy': 2}],
				}
			),
			content_type='application/json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['links_created'], 1)

	@patch('indexerapp.admin.list_zotero_collection_items')
	def test_zotero_collection_items_endpoint_returns_flattened_items(self, list_zotero_collection_items_mock):
		list_zotero_collection_items_mock.return_value = [
			{
				'node_type': 'item',
				'key': 'ITEM1234',
				'label': 'Flattened nested item',
				'hierarchy': 2,
				'item_type': 'book',
			}
		]

		response = self.client.get(
			reverse('admin:indexerapp_bibliography_zotero_importer_collection_items'),
			{'collection_key': 'COLL1234', 'hierarchy': 1},
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['items'][0]['key'], 'ITEM1234')


class ContentCSVExportViewTests(TestCase):
	def test_content_csv_export_keeps_rubric_and_digital_page_columns_in_order(self):
		manuscript = Manuscripts.objects.create(name='CSV manuscript', display_as_main=True)
		content = Content.objects.create(
			manuscript_uuid=manuscript,
			formula_text='Lorem ipsum',
			rubric_name_from_ms='Ingressus',
			digital_page_number=77,
		)

		response = self.client.get(reverse('content_csv_export_uuid', args=(manuscript.uuid,)))

		self.assertEqual(response.status_code, 200)
		rows = list(csv.reader(response.content.decode('utf-8').splitlines()))
		headers = rows[0]
		values = rows[1]
		self.assertEqual(values[headers.index('rubric_name_from_ms')], 'Ingressus')
		self.assertEqual(values[headers.index('digital_page_number')], '77')


class MSGalleryDeletePermissionTests(TestCase):
	def setUp(self):
		self.manuscript = Manuscripts.objects.create(name='Gallery manuscript', display_as_main=True)
		self.image = Image.objects.create(manuscript_uuid=self.manuscript, name='Test image')

	def test_delete_requires_authentication(self):
		response = self.client.delete(
			reverse('ms_gallery'),
			data=json.dumps({'manuscript_uuid': str(self.manuscript.uuid), 'image_uuid': str(self.image.uuid)}),
			content_type='application/json',
		)

		self.assertEqual(response.status_code, 401)

	def test_delete_requires_superuser(self):
		user = get_user_model().objects.create_user(username='gallery-user', password='Secret123!pass')
		self.client.force_login(user)

		response = self.client.delete(
			reverse('ms_gallery'),
			data=json.dumps({'manuscript_uuid': str(self.manuscript.uuid), 'image_uuid': str(self.image.uuid)}),
			content_type='application/json',
		)

		self.assertEqual(response.status_code, 403)


class ManuscriptUUIDLookupViewTests(TestCase):
	def test_manuscripts_datatable_works_without_project_id_and_exposes_uuid(self):
		manuscript = Manuscripts.objects.create(name='Datatable manuscript', display_as_main=True)

		response = self.client.get(reverse('manuscripts-list'), {'format': 'datatables', 'length': 1})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertGreaterEqual(payload['recordsTotal'], 1)
		row = next(item for item in payload['data'] if item['uuid'] == str(manuscript.uuid))
		self.assertNotIn('id', row)

	def test_manuscripts_datatable_accepts_legacy_column_names(self):
		Manuscripts.objects.create(name='Legacy column manuscript', display_as_main=True)

		response = self.client.get(
			reverse('manuscripts-list'),
			{
				'format': 'datatables',
				'length': 10,
				'columns[0][data]': 'dating',
				'columns[1][data]': 'name',
				'order[0][column]': '0',
				'order[0][dir]': 'asc',
			},
		)

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertGreaterEqual(payload['recordsTotal'], 1)

	def test_manuscripts_datatable_exposes_source_project_metadata(self):
		manuscript = Manuscripts.objects.create(name='Project metadata manuscript', display_as_main=True)
		project = Projects.objects.create(
			name='eCatalogus source',
			icon='https://example.com/logo.png',
			project_url='https://example.com/project',
		)
		MSProjects.objects.create(manuscript_uuid=manuscript, project_uuid=project)

		response = self.client.get(reverse('manuscripts-list'), {'format': 'datatables', 'length': 10})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		row = next(item for item in payload['data'] if item['uuid'] == str(manuscript.uuid))
		self.assertEqual(row['source_project_name'], 'eCatalogus source')
		self.assertEqual(row['source_project_icon'], 'https://example.com/logo.png')
		self.assertEqual(row['source_project_url'], 'https://example.com/project')
		self.assertEqual(row['source_project_uuid'], str(project.uuid))

	def test_manuscripts_datatable_filters_by_source_project_uuid(self):
		selected = Manuscripts.objects.create(name='Selected source project manuscript', display_as_main=True)
		other = Manuscripts.objects.create(name='Other source project manuscript', display_as_main=True)
		selected_project = Projects.objects.create(name='Selected project')
		other_project = Projects.objects.create(name='Other project')
		MSProjects.objects.create(manuscript_uuid=selected, project_uuid=selected_project)
		MSProjects.objects.create(manuscript_uuid=other, project_uuid=other_project)

		response = self.client.get(
			reverse('manuscripts-list'),
			{'format': 'datatables', 'source_project': str(selected_project.uuid), 'length': 10},
		)

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['recordsFiltered'], 1)
		self.assertEqual([row['name'] for row in payload['data']], ['Selected source project manuscript'])

	def test_manuscripts_datatable_filters_by_legacy_project_id_after_uuid_fk_drop(self):
		selected = Manuscripts.objects.create(name='Legacy projectId selected manuscript', display_as_main=True)
		other = Manuscripts.objects.create(name='Legacy projectId other manuscript', display_as_main=True)
		selected_project = Projects.objects.create(name='Legacy selected project')
		other_project = Projects.objects.create(name='Legacy other project')
		MSProjects.objects.create(manuscript_uuid=selected, project_uuid=selected_project)
		MSProjects.objects.create(manuscript_uuid=other, project_uuid=other_project)

		response = self.client.get(
			reverse('manuscripts-list'),
			{'format': 'datatables', 'projectId': str(selected_project.id), 'length': 10},
		)

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['recordsFiltered'], 1)
		self.assertEqual([row['name'] for row in payload['data']], ['Legacy projectId selected manuscript'])

	def test_manuscripts_datatable_renders_blank_nullable_place_names(self):
		manuscript = Manuscripts.objects.create(name='Nullable place manuscript', display_as_main=True)

		response = self.client.get(reverse('manuscripts-list'), {'format': 'datatables', 'length': 100})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		row = next(item for item in payload['data'] if item['uuid'] == str(manuscript.uuid))
		self.assertEqual(row['place_of_origin_name'], '')
		self.assertEqual(row['binding_place_name'], '')

	def test_manuscripts_datatable_filters_by_liturgical_genre_uuid(self):
		selected = Manuscripts.objects.create(name='Genre-selected manuscript')
		other = Manuscripts.objects.create(name='Genre-other manuscript')
		genre = LiturgicalGenres.objects.create(title='Sacramentary')
		other_genre = LiturgicalGenres.objects.create(title='Psalter')
		ManuscriptGenres.objects.create(manuscript_uuid=selected, genre_uuid=genre)
		ManuscriptGenres.objects.create(manuscript_uuid=other, genre_uuid=other_genre)

		response = self.client.get(
			reverse('manuscripts-list'),
			{'format': 'datatables', 'liturgical_genre': str(genre.uuid), 'length': 10},
		)

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['recordsFiltered'], 1)
		self.assertEqual([row['name'] for row in payload['data']], ['Genre-selected manuscript'])

	def test_manuscripts_datatable_filters_by_all_script_name_uuids(self):
		selected = Manuscripts.objects.create(name='Script-selected manuscript')
		partial = Manuscripts.objects.create(name='Script-partial manuscript')
		hand = Hands.objects.create(name='Hand filter')
		script_a = ScriptNames.objects.create(name='Textura')
		script_b = ScriptNames.objects.create(name='Rotunda')

		ManuscriptHands.objects.create(
			manuscript=selected,
			hand=hand,
			script_name=script_a,
			sequence_in_ms=1,
			where_in_ms_from='1r',
		)
		ManuscriptHands.objects.create(
			manuscript=selected,
			hand=hand,
			script_name=script_b,
			sequence_in_ms=2,
			where_in_ms_from='2r',
		)
		ManuscriptHands.objects.create(
			manuscript=partial,
			hand=hand,
			script_name=script_a,
			sequence_in_ms=1,
			where_in_ms_from='3r',
		)

		response = self.client.get(
			reverse('manuscripts-list'),
			{
				'format': 'datatables',
				'script_name_select': f'{script_a.uuid};{script_b.uuid}',
				'length': 10,
			},
		)

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['recordsFiltered'], 1)
		self.assertEqual([row['name'] for row in payload['data']], ['Script-selected manuscript'])

	def test_liturgical_genres_autocomplete_returns_uuid(self):
		user = get_user_model().objects.create_user('autocomplete-user', 'auto@example.com', 'secret')
		genre = LiturgicalGenres.objects.create(title='Genre autocomplete')
		self.client.force_login(user)

		response = self.client.get(reverse('liturgical-genres-autocomplete'), {'q': 'Genre'})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		result = next(item for item in payload['results'] if item['text'] == genre.title)
		self.assertEqual(result['uuid'], str(genre.uuid))
		self.assertEqual(result['id'], str(genre.uuid))
		self.assertEqual(result['pk'], str(genre.pk))

	def test_projects_autocomplete_returns_uuid(self):
		user = get_user_model().objects.create_user('project-autocomplete-user', 'project-auto@example.com', 'secret')
		project = Projects.objects.create(name='Project autocomplete')
		manuscript = Manuscripts.objects.create(name='Autocomplete manuscript', display_as_main=True)
		MSProjects.objects.create(manuscript_uuid=manuscript, project_uuid=project)
		self.client.force_login(user)

		response = self.client.get(reverse('projects-autocomplete'), {'q': 'Project'})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		result = next(item for item in payload['results'] if item['text'] == project.name)
		self.assertEqual(result['uuid'], str(project.uuid))
		self.assertEqual(str(result['id']), str(project.uuid))
		self.assertEqual(str(result['pk']), str(project.pk))

	def test_manuscripts_autocomplete_main_filters_by_legacy_project_id_after_uuid_fk_drop(self):
		user = get_user_model().objects.create_user('ms-main-auto-user', 'ms-main-auto@example.com', 'secret')
		selected_project = Projects.objects.create(name='Autocomplete selected project')
		other_project = Projects.objects.create(name='Autocomplete other project')
		selected = Manuscripts.objects.create(name='Autocomplete selected manuscript', display_as_main=True)
		other = Manuscripts.objects.create(name='Autocomplete other manuscript', display_as_main=True)
		MSProjects.objects.create(manuscript_uuid=selected, project_uuid=selected_project)
		MSProjects.objects.create(manuscript_uuid=other, project_uuid=other_project)
		self.client.force_login(user)

		response = self.client.get(reverse('manuscripts-autocomplete-main'), {'project_id': selected_project.id, 'q': 'Autocomplete'})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual([item['text'] for item in payload['results']], ['Autocomplete selected manuscript'])

	def test_ms_foreign_id_autocomplete_filters_by_legacy_project_id_after_uuid_fk_drop(self):
		selected_project = Projects.objects.create(name='ForeignId selected project')
		other_project = Projects.objects.create(name='ForeignId other project')
		selected = Manuscripts.objects.create(name='ForeignId selected manuscript', foreign_id='F-SELECTED', display_as_main=True)
		other = Manuscripts.objects.create(name='ForeignId other manuscript', foreign_id='F-OTHER', display_as_main=True)
		MSProjects.objects.create(manuscript_uuid=selected, project_uuid=selected_project)
		MSProjects.objects.create(manuscript_uuid=other, project_uuid=other_project)

		response = self.client.get(reverse('ms-foreign-id-autocomplete'), {'project_id': selected_project.id, 'q': 'F-'})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual([item['text'] for item in payload['results']], ['F-SELECTED'])

	def test_ms_shelf_mark_autocomplete_filters_by_legacy_project_id_after_uuid_fk_drop(self):
		selected_project = Projects.objects.create(name='ShelfMark selected project')
		other_project = Projects.objects.create(name='ShelfMark other project')
		selected = Manuscripts.objects.create(name='ShelfMark selected manuscript', shelf_mark='SM-SELECTED', display_as_main=True)
		other = Manuscripts.objects.create(name='ShelfMark other manuscript', shelf_mark='SM-OTHER', display_as_main=True)
		MSProjects.objects.create(manuscript_uuid=selected, project_uuid=selected_project)
		MSProjects.objects.create(manuscript_uuid=other, project_uuid=other_project)

		response = self.client.get(reverse('ms-shelf-mark-autocomplete'), {'project_id': selected_project.id, 'q': 'SM-'})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual([item['text'] for item in payload['results']], ['SM-SELECTED'])

	def test_ms_place_of_origins_autocomplete_uses_related_uuid_join(self):
		place = Places.objects.create(city_today_eng='Origin autocomplete place')
		Manuscripts.objects.create(
			name='Origin autocomplete manuscript',
			place_of_origin_uuid=place,
			display_as_main=True,
		)

		response = self.client.get(reverse('ms-place-of-origins-autocomplete'), {'q': 'Origin'})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual([item['id'] for item in payload['results']], [str(place.uuid)])

	def test_ms_binding_date_autocomplete_uses_related_uuid_join(self):
		dating = TimeReference.objects.create(
			time_description='Binding autocomplete date',
			century_from=12,
			century_to=12,
			year_from=1100,
			year_to=1199,
		)
		Manuscripts.objects.create(
			name='Binding autocomplete manuscript',
			binding_date_uuid=dating,
			display_as_main=True,
		)

		response = self.client.get(reverse('ms-binding-date-autocomplete'), {'q': 'Binding'})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual([item['id'] for item in payload['results']], [str(dating.uuid)])

	def test_time_reference_autocomplete_returns_uuid(self):
		user = get_user_model().objects.create_user('time-reference-autocomplete-user', 'time-auto@example.com', 'secret')
		dating = TimeReference.objects.create(
			time_description='Generic time autocomplete',
			century_from=13,
			century_to=13,
			year_from=1200,
			year_to=1299,
		)
		self.client.force_login(user)

		response = self.client.get(reverse('time-reference-autocomplete'), {'q': 'Generic'})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		result = next(item for item in payload['results'] if item['text'] == dating.time_description)
		self.assertEqual(result['uuid'], str(dating.uuid))
		self.assertEqual(str(result['id']), str(dating.uuid))

	def test_get_all_manuscript_names_filters_by_legacy_project_id_after_uuid_fk_drop(self):
		selected_project = Projects.objects.create(name='AI selected project')
		other_project = Projects.objects.create(name='AI other project')
		selected = Manuscripts.objects.create(name='AI selected manuscript', display_as_main=True)
		other = Manuscripts.objects.create(name='AI other manuscript', display_as_main=True)
		MSProjects.objects.create(manuscript_uuid=selected, project_uuid=selected_project)
		MSProjects.objects.create(manuscript_uuid=other, project_uuid=other_project)

		csv_data = get_all_manuscript_names(selected_project.id)

		self.assertIn('AI selected manuscript', csv_data)
		self.assertNotIn('AI other manuscript', csv_data)

	def test_formula_autocomplete_returns_uuid(self):
		user = get_user_model().objects.create_user('formula-autocomplete-user', 'formula-auto@example.com', 'secret')
		formula = Formulas.objects.create(co_no='F-autocomplete', text='Formula autocomplete')
		self.client.force_login(user)

		response = self.client.get(reverse('formula-autocomplete'), {'q': 'Formula'})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		result = next(item for item in payload['results'] if item['text'] == formula.text)
		self.assertEqual(result['uuid'], str(formula.uuid))
		self.assertEqual(str(result['id']), str(formula.uuid))
		self.assertEqual(str(result['pk']), str(formula.pk))

	def test_formulas_index_used_in_links_are_uuid_first(self):
		manuscript = Manuscripts.objects.create(name='Formula index manuscript')
		formula = Formulas.objects.create(co_no='F-index', text='Formula index text')
		Content.objects.create(manuscript_uuid=manuscript, formula_uuid=formula, sequence_in_ms=1)

		response = self.client.get(reverse('formulas_index-list'))

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		row = next(item for item in payload['results'] if item['id'] == formula.id)
		self.assertEqual(row['used_in'][0]['uuid'], str(manuscript.uuid))
		self.assertNotIn('id', row['used_in'][0])

	def test_ritenames_autocomplete_returns_uuid(self):
		user = get_user_model().objects.create_user('ritename-autocomplete-user', 'rite-auto@example.com', 'secret')
		ritename = RiteNames.objects.create(name='Rite autocomplete')
		self.client.force_login(user)

		response = self.client.get(reverse('ritenames-autocomplete'), {'q': 'Rite'})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		result = next(item for item in payload['results'] if item['text'] == ritename.name)
		self.assertEqual(result['uuid'], str(ritename.uuid))
		self.assertEqual(str(result['id']), str(ritename.uuid))
		self.assertEqual(str(result['pk']), str(ritename.pk))

	def test_rites_index_used_in_links_are_uuid_first(self):
		manuscript = Manuscripts.objects.create(name='Rites index manuscript')
		ritename = RiteNames.objects.create(name='Rite index name')
		Content.objects.create(manuscript_uuid=manuscript, rubric_uuid=ritename, sequence_in_ms=1)

		response = self.client.get(reverse('rites_index-list'))

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		row = next(item for item in payload['results'] if item['id'] == ritename.id)
		self.assertEqual(row['used_in'][0]['uuid'], str(manuscript.uuid))
		self.assertNotIn('id', row['used_in'][0])

	def test_subjects_index_used_in_links_are_uuid_first(self):
		manuscript = Manuscripts.objects.create(name='Subjects index manuscript')
		subject = Subjects.objects.create(name='Subject index name')
		decoration_type = DecorationTypes.objects.create(name='Initial')
		decoration = Decoration.objects.create(
			manuscript_uuid=manuscript,
			decoration_type_uuid=decoration_type,
			where_in_ms_from='1r',
		)
		DecorationSubjects.objects.create(decoration_uuid=decoration, subject_uuid=subject)

		response = self.client.get(reverse('subjects_index-list'))

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		row = next(item for item in payload['results'] if item['id'] == subject.id)
		self.assertEqual(row['used_in'][0]['uuid'], str(manuscript.uuid))
		self.assertNotIn('id', row['used_in'][0])

	def test_ms_info_accepts_manuscript_uuid(self):
		manuscript = Manuscripts.objects.create(name='UUID manuscript')

		response = self.client.get(reverse('ms_info'), {'manuscript_uuid': str(manuscript.uuid)})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['manuscript']['uuid'], str(manuscript.uuid))
		self.assertEqual(payload['manuscript']['name'], 'UUID manuscript')

	def test_ms_info_reads_debate_bound_by_object_uuid(self):
		manuscript = Manuscripts.objects.create(name='UUID debate manuscript')
		bibliography = Bibliography.objects.create(title='UUID debate bibliography')
		content_type = ContentType.objects.get_for_model(Manuscripts)
		AttributeDebate.objects.create(
			content_type=content_type,
			object_uuid=manuscript.uuid,
			bibliography=bibliography,
			field_name='name',
			text='UUID debate text',
		)

		response = self.client.get(reverse('ms_info'), {'manuscript_uuid': str(manuscript.uuid)})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['debate'][0]['text'], 'UUID debate text')
		self.assertEqual(payload['debate'][0]['field_name'], 'name')

	def test_attribute_debate_content_object_resolves_by_object_uuid(self):
		manuscript = Manuscripts.objects.create(name='UUID-bound debate manuscript')
		bibliography = Bibliography.objects.create(title='UUID-bound debate bibliography')
		content_type = ContentType.objects.get_for_model(Manuscripts)

		debate = AttributeDebate.objects.create(
			content_type=content_type,
			object_uuid=manuscript.uuid,
			bibliography=bibliography,
			field_name='name',
			text='UUID debate text',
		)

		self.assertEqual(debate.content_object, manuscript)

	def test_get_obj_dictionary_keeps_uuid_fk_values_raw(self):
		manuscript = Manuscripts.objects.create(name='Dictionary manuscript')
		condition = Condition.objects.create(manuscript_uuid=manuscript)

		payload = get_obj_dictionary(condition, skip_fields=[])

		self.assertEqual(payload['manuscript_uuid'], str(manuscript.uuid))
		self.assertEqual(payload['manuscript'], str(manuscript))

	def test_ms_info_exposes_source_project_metadata(self):
		manuscript = Manuscripts.objects.create(name='UUID manuscript with source project')
		project = Projects.objects.create(
			name='Main info project',
			icon='https://example.com/main-info-project.svg',
			project_url='https://example.com/main-info-project',
		)
		MSProjects.objects.create(manuscript_uuid=manuscript, project_uuid=project)

		response = self.client.get(reverse('ms_info'), {'manuscript_uuid': str(manuscript.uuid)})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['manuscript']['source_project_name'], 'Main info project')
		self.assertEqual(payload['manuscript']['source_project_icon'], 'https://example.com/main-info-project.svg')
		self.assertEqual(payload['manuscript']['source_project_url'], 'https://example.com/main-info-project')

	def test_ms_info_rejects_legacy_manuscript_id_selector(self):
		manuscript = Manuscripts.objects.create(name='Legacy selector manuscript')

		response = self.client.get(reverse('ms_info'), {'manuscript_id': manuscript.id})

		self.assertEqual(response.status_code, 404)

	def test_ms_gallery_accepts_manuscript_uuid(self):
		manuscript = Manuscripts.objects.create(name='Gallery manuscript')
		Image.objects.create(manuscript_uuid=manuscript, name='Gallery image')

		response = self.client.get(reverse('ms_gallery'), {'manuscript_uuid': str(manuscript.uuid)})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['manuscript_uuid'], str(manuscript.uuid))
		self.assertNotIn('manuscript_id', payload)
		self.assertEqual(len(payload['images']), 1)
		self.assertEqual(payload['images'][0]['uuid'], str(manuscript.images.first().uuid))
		self.assertNotIn('id', payload['images'][0])

	def test_ms_gallery_upload_accepts_manuscript_uuid(self):
		manuscript = Manuscripts.objects.create(name='Upload manuscript')
		uploaded = SimpleUploadedFile('gallery.txt', b'abc', content_type='text/plain')
		# Uploads require an authorised account; reading the gallery does not.
		self.client.force_login(
			get_user_model().objects.create_superuser(
				'gallery-upload-admin', 'gallery-upload-admin@example.com', 'secret'
			)
		)

		response = self.client.post(
			reverse('ms_gallery'),
			{'manuscript_uuid': str(manuscript.uuid), 'images': [uploaded]},
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(Image.objects.filter(manuscript_uuid=manuscript).count(), 1)
		self.assertIn('uuid', response.json()['created'][0])

	def test_ms_gallery_upload_rejects_anonymous(self):
		manuscript = Manuscripts.objects.create(name='Anonymous upload manuscript')
		uploaded = SimpleUploadedFile('gallery.txt', b'abc', content_type='text/plain')

		response = self.client.post(
			reverse('ms_gallery'),
			{'manuscript_uuid': str(manuscript.uuid), 'images': [uploaded]},
		)

		self.assertEqual(response.status_code, 401)
		self.assertEqual(Image.objects.filter(manuscript_uuid=manuscript).count(), 0)

	def test_ms_gallery_read_stays_public(self):
		manuscript = Manuscripts.objects.create(name='Public gallery manuscript')

		response = self.client.get(reverse('ms_gallery'), {'manuscript_uuid': str(manuscript.uuid)})

		self.assertEqual(response.status_code, 200)

	def test_ms_gallery_delete_accepts_image_uuid(self):
		manuscript = Manuscripts.objects.create(name='Delete gallery manuscript')
		image = Image.objects.create(manuscript_uuid=manuscript, name='Delete image')
		user = get_user_model().objects.create_superuser(
			username='gallery-delete-admin',
			email='gallery-delete-admin@example.com',
			password='Secret123!pass',
		)
		self.client.force_login(user)

		response = self.client.delete(
			reverse('ms_gallery'),
			data=json.dumps({'manuscript_uuid': str(manuscript.uuid), 'image_uuid': str(image.uuid)}),
			content_type='application/json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['image_uuid'], str(image.uuid))
		self.assertFalse(Image.objects.filter(pk=image.pk).exists())

	def test_layouts_info_uses_uuid_without_legacy_id(self):
		manuscript = Manuscripts.objects.create(name='Layouts manuscript')
		layout = Layouts.objects.create(manuscript_uuid=manuscript, name='Layout A')

		response = self.client.get(reverse('layouts_info'), {'manuscript_uuid': str(manuscript.uuid)})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['data'][0]['uuid'], str(layout.uuid))
		self.assertNotIn('id', payload['data'][0])

	def test_condition_info_uses_uuid_without_legacy_id(self):
		manuscript = Manuscripts.objects.create(name='Condition manuscript')
		condition = Condition.objects.create(manuscript_uuid=manuscript)

		response = self.client.get(reverse('condition_info'), {'manuscript_uuid': str(manuscript.uuid)})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['data'][0]['uuid'], str(condition.uuid))
		self.assertNotIn('id', payload['data'][0])

	def test_decoration_info_keeps_uuid_payloads_after_shadow_fk_conversion(self):
		manuscript = Manuscripts.objects.create(name='Decoration manuscript')
		formula = Formulas.objects.create(co_no='Decor-formula', text='Decoration content formula')
		content = Content.objects.create(manuscript_uuid=manuscript, formula_uuid=formula, sequence_in_ms=1)
		feast_rank = FeastRanks.objects.create(name='Major feast')
		calendar = Calendar.objects.create(
			manuscript_uuid=manuscript,
			content_uuid=content,
			feast_rank_uuid=feast_rank,
			latin_name='Kal. Ian.',
			feast_name='Circumcision',
			littera_dominicalis='A',
		)
		decoration_type = DecorationTypes.objects.create(name='Initial')
		decoration = Decoration.objects.create(
			manuscript_uuid=manuscript,
			content_uuid=content,
			calendar_uuid=calendar,
			decoration_type_uuid=decoration_type,
			data_contributor_uuid=Contributors.objects.create(initials='DEC', first_name='Dec', last_name='Contributor'),
			where_in_ms_from='1r',
		)
		Decoration.objects.create(
			manuscript_uuid=manuscript,
			content_uuid=content,
			calendar_uuid=calendar,
			decoration_type_uuid=DecorationTypes.objects.create(name='Miniatures'),
			where_in_ms_from='2r',
		)

		response = self.client.get(
			reverse('decoration_info'),
			{'manuscript_uuid': str(manuscript.uuid), 'decoration_type': 'initial'},
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.json()['data']), 1)
		payload = response.json()['data'][0]
		self.assertEqual(payload['uuid'], str(decoration.uuid))
		self.assertEqual(payload['manuscript_uuid'], str(manuscript.uuid))
		self.assertEqual(payload['content_uuid'], str(content.uuid))
		self.assertEqual(payload['calendar_uuid'], str(calendar.uuid))
		self.assertEqual(payload['decoration_type_uuid'], str(decoration_type.uuid))
		self.assertEqual(payload['content'], str(content))
		self.assertEqual(payload['calendar'], str(calendar))
		self.assertEqual(payload['decoration_type'], 'Initial')
		self.assertEqual(payload['data_contributor'], 'Dec Contributor')
		self.assertNotIn('id', payload)

	def test_manuscript_info_views_expose_legacy_datatable_keys(self):
		manuscript = Manuscripts.objects.create(name='Legacy datatable manuscript')
		contributor = Contributors.objects.create(initials='LDT', first_name='Legacy', last_name='Contributor')
		time_reference = TimeReference.objects.create(
			time_description='12th century',
			century_from=12,
			century_to=12,
			year_from=1100,
			year_to=1199,
		)
		place = Places.objects.create(
			country_today_eng='Poland',
			city_today_eng='Gniezno',
			repository_today_eng='Cathedral Library',
		)
		layout = Layouts.objects.create(
			manuscript_uuid=manuscript,
			name='Layout A',
			where_in_ms_from='1r',
			data_contributor_uuid=contributor,
		)
		hand = Hands.objects.create(name='Hand A')
		script = ScriptNames.objects.create(name='Caroline')
		ManuscriptHands.objects.create(
			manuscript_uuid=manuscript,
			hand_uuid=hand,
			script_name_uuid=script,
			sequence_in_ms=1,
			where_in_ms_from='1r',
			is_main_text=True,
			data_contributor_uuid=contributor,
		)
		origin = Origins.objects.create(
			manuscript_uuid=manuscript,
			origins_date_uuid=time_reference,
			origins_place_uuid=place,
			data_contributor_uuid=contributor,
		)
		music_notation_name = MusicNotationNames.objects.create(name='Neumes')
		music_notation = ManuscriptMusicNotations.objects.create(
			manuscript_uuid=manuscript,
			music_notation_name_uuid=music_notation_name,
			sequence_in_ms=1,
			where_in_ms_from='1r',
			dating_uuid=time_reference,
			data_contributor_uuid=contributor,
		)
		watermark = Watermarks.objects.create(name='Bull head', data_contributor_uuid=contributor)
		ManuscriptWatermarks.objects.create(
			manuscript_uuid=manuscript,
			watermark_uuid=watermark,
			where_in_manuscript='1r',
		)
		quire = Quires.objects.create(
			manuscript_uuid=manuscript,
			sequence_of_the_quire=1,
			type_of_the_quire='binion',
			where_in_ms_from='1r',
			data_contributor_uuid=contributor,
		)
		provenance = Provenance.objects.create(
			manuscript_uuid=manuscript,
			date_from_uuid=time_reference,
			date_to_uuid=time_reference,
			place_uuid=place,
			timeline_sequence=1,
			data_contributor_uuid=contributor,
		)

		layouts_payload = self.client.get(reverse('layouts_info'), {'manuscript_uuid': str(manuscript.uuid)}).json()['data'][0]
		hands_payload = self.client.get(reverse('hands_info'), {'manuscript_uuid': str(manuscript.uuid), 'is_main_text': 'true'}).json()['data'][0]
		origins_payload = self.client.get(reverse('origins_info'), {'manuscript_uuid': str(manuscript.uuid)}).json()['data'][0]
		music_payload = self.client.get(reverse('music_notation_info'), {'manuscript_uuid': str(manuscript.uuid)}).json()['data'][0]
		watermarks_payload = self.client.get(reverse('watermarks_info'), {'manuscript_uuid': str(manuscript.uuid)}).json()['data'][0]
		quires_payload = self.client.get(reverse('quires_info'), {'manuscript_uuid': str(manuscript.uuid)}).json()['data'][0]
		provenance_payload = self.client.get(reverse('provenance_info'), {'manuscript_uuid': str(manuscript.uuid)}).json()['data'][0]

		self.assertEqual(layouts_payload['uuid'], str(layout.uuid))
		self.assertEqual(layouts_payload['data_contributor'], str(contributor))
		self.assertEqual(hands_payload['hand'], str(hand))
		self.assertEqual(hands_payload['script_name'], str(script))
		self.assertEqual(hands_payload['data_contributor'], str(contributor))
		self.assertEqual(origins_payload['origins_date'], str(time_reference))
		self.assertEqual(origins_payload['origins_place'], str(place))
		self.assertEqual(origins_payload['data_contributor'], str(contributor))
		self.assertEqual(music_payload['music_notation_name'], str(music_notation_name))
		self.assertEqual(music_payload['dating'], str(time_reference))
		self.assertEqual(music_payload['data_contributor'], str(contributor))
		self.assertEqual(watermarks_payload['data_contributor'], str(contributor))
		self.assertEqual(quires_payload['data_contributor'], str(contributor))
		self.assertEqual(provenance_payload['date_from'], str(time_reference))
		self.assertEqual(provenance_payload['date_to'], str(time_reference))
		self.assertEqual(provenance_payload['place'], str(place))
		self.assertEqual(provenance_payload['data_contributor'], str(contributor))

	def test_binding_info_keeps_uuid_payloads_after_shadow_fk_conversion(self):
		manuscript = Manuscripts.objects.create(name='Binding manuscript')
		binding_type = BindingTypes.objects.create(name='Codex')
		binding_style = BindingStyles.objects.create(name='Romanesque')
		binding = Binding.objects.create(
			manuscript_uuid=manuscript,
			type_of_binding_uuid=binding_type,
			style_of_binding_uuid=binding_style,
		)
		material = BindingMaterials.objects.create(name='Leather')
		decoration_type = BindingDecorationTypes.objects.create(name='Bosses')
		component = BindingComponents.objects.create(name='Strap')
		ManuscriptBindingMaterials.objects.create(manuscript_uuid=manuscript, material_uuid=material)
		ManuscriptBindingDecorations.objects.create(manuscript_uuid=manuscript, decoration_uuid=decoration_type)
		ManuscriptBindingComponents.objects.create(manuscript_uuid=manuscript, component_uuid=component)

		response = self.client.get(reverse('binding_info'), {'manuscript_uuid': str(manuscript.uuid)})

		self.assertEqual(response.status_code, 200)
		payload = response.json()['info']
		self.assertEqual(payload['uuid'], str(binding.uuid))
		self.assertEqual(payload['manuscript_uuid'], str(manuscript.uuid))
		self.assertEqual(payload['type_of_binding_uuid'], str(binding_type.uuid))
		self.assertEqual(payload['style_of_binding_uuid'], str(binding_style.uuid))
		self.assertEqual(payload['materials'], 'Leather')
		self.assertEqual(payload['decorations'], 'Bosses')
		self.assertEqual(payload['components'], 'Strap')
		self.assertNotIn('id', payload)

	def test_content_viewset_filters_by_manuscript_uuid(self):
		selected = Manuscripts.objects.create(name='Selected manuscript', display_as_main=True)
		other = Manuscripts.objects.create(name='Other manuscript', display_as_main=True)
		selected_content = Content.objects.create(manuscript_uuid=selected, comments='selected')
		Content.objects.create(manuscript_uuid=other, comments='other')

		response = self.client.get(reverse('content-list'), {'manuscript_uuid': str(selected.uuid)})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['count'], 1)
		self.assertEqual(len(payload['results']), 1)
		self.assertEqual(payload['results'][0]['manuscript'], str(selected.uuid))
		self.assertEqual(payload['results'][0]['manuscript_name'], 'Selected manuscript')
		self.assertEqual(payload['results'][0]['uuid'], str(selected_content.uuid))
		self.assertNotIn('id', payload['results'][0])

	def test_hands_viewset_filters_by_manuscript_uuid(self):
		selected = Manuscripts.objects.create(name='Selected hands manuscript')
		other = Manuscripts.objects.create(name='Other hands manuscript')
		hand = Hands.objects.create(name='Hand A')
		script = ScriptNames.objects.create(name='Script A')
		ManuscriptHands.objects.create(
			manuscript=selected,
			hand=hand,
			script_name=script,
			sequence_in_ms=1,
			where_in_ms_from='1r',
		)
		ManuscriptHands.objects.create(
			manuscript=other,
			hand=hand,
			script_name=script,
			sequence_in_ms=2,
			where_in_ms_from='2r',
		)

		response = self.client.get(reverse('hands-list'), {'ms_uuid': str(selected.uuid)})

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload['count'], 1)
		self.assertEqual(len(payload['results']), 1)
		self.assertEqual(payload['results'][0]['manuscript'], 'Selected hands manuscript')
		self.assertNotIn('id', payload['results'][0])

	def test_compare_formulas_json_accepts_manuscript_uuid(self):
		left = Manuscripts.objects.create(name='Left compare manuscript')
		right = Manuscripts.objects.create(name='Right compare manuscript')
		formula = Formulas.objects.create(co_no='F-1', text='Formula text')
		Content.objects.create(manuscript_uuid=left, formula_uuid=formula, sequence_in_ms=1)
		Content.objects.create(manuscript_uuid=right, formula_uuid=formula, sequence_in_ms=2)

		response = self.client.get(
			reverse('compare_formulas_json'),
			{'left': str(left.uuid), 'right': str(right.uuid)},
		)

		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(len(payload), 2)
		self.assertEqual({row['Table'] for row in payload}, {'Left compare manuscript', 'Right compare manuscript'})

	def test_ms_tei_accepts_manuscript_uuid(self):
		manuscript = Manuscripts.objects.create(name='TEI manuscript')

		response = self.client.get(reverse('ms_tei'), {'manuscript_uuid': str(manuscript.uuid)})

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response['Content-Type'], 'application/xml')

	def test_ms_tei_rejects_legacy_manuscript_id_selector(self):
		manuscript = Manuscripts.objects.create(name='Legacy TEI manuscript')

		response = self.client.get(reverse('ms_tei'), {'manuscript_id': manuscript.id})

		self.assertEqual(response.status_code, 404)

	def test_manuscript_tei_xml_accepts_manuscript_uuid(self):
		manuscript = Manuscripts.objects.create(name='TEI XML manuscript')

		response = self.client.get(reverse('manuscript_tei_xml'), {'manuscript_uuid': str(manuscript.uuid)})

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response['Content-Type'], 'application/xml')

	def test_content_csv_export_uuid_route_accepts_manuscript_uuid(self):
		manuscript = Manuscripts.objects.create(name='CSV manuscript')
		Content.objects.create(manuscript_uuid=manuscript, comments='csv row')

		response = self.client.get(reverse('content_csv_export_uuid', kwargs={'manuscript_uuid': manuscript.uuid}))

		self.assertEqual(response.status_code, 200)
		self.assertIn('CSV_manuscript_content.csv', response['Content-Disposition'])
		header = response.content.decode('utf-8-sig').splitlines()[0]
		self.assertEqual(header.split(','), [col.name for col in CONTENT_IMPORT_SPEC.columns])
		self.assertIn('csv row', response.content.decode())

	def test_content_csv_export_legacy_int_route_is_unavailable(self):
		with self.assertRaises(NoReverseMatch):
			reverse('content_csv_export', kwargs={'manuscript_id': 1})

	def test_content_import_accepts_manuscript_uuid_payload(self):
		# Import endpoints now require an authorised account.
		self.client.force_login(
			get_user_model().objects.create_superuser(
				'import-admin-1', 'import-admin-1@example.com', 'secret'
			)
		)
		manuscript = Manuscripts.objects.create(name='Imported manuscript')

		response = self.client.post(
			reverse('content_import'),
			data=json.dumps([
				{
					'manuscript_uuid': str(manuscript.uuid),
					'formula_id': '',
					'formula_text_from_ms': 'Imported text',
					'sequence_in_ms': 1,
					'where_in_ms_from': '1r',
					'where_in_ms_to': '1v',
					'digital_page_number': '',
					'rubric_name_from_ms': '',
					'subrubric_name_from_ms': '',
					'rubric_id': '',
					'rubric_sequence_in_the_MS': '',
					'original_or_added': '',
					'biblical_reference': '',
					'reference_to_other_items': '',
					'edition_index': '',
					'edition_subindex': '',
					'comments': '',
					'function_id': '',
					'subfunction_id': '',
					'liturgical_genre_id': '',
					'music_notation_id': '',
					'quire_id': '',
					'section_id': '',
					'subsection_id': '',
					'contributor_id': '',
					'entry_date': '',
				}
			]),
			content_type='application/json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['info'], 'success')
		self.assertTrue(Content.objects.filter(manuscript_uuid=manuscript, formula_text='Imported text').exists())

	def test_content_import_rejects_legacy_manuscript_id_payload(self):
		# Import endpoints now require an authorised account.
		self.client.force_login(
			get_user_model().objects.create_superuser(
				'import-admin-2', 'import-admin-2@example.com', 'secret'
			)
		)
		manuscript = Manuscripts.objects.create(name='Legacy imported manuscript')

		response = self.client.post(
			reverse('content_import'),
			data=json.dumps([
				{
					'manuscript_id': manuscript.id,
					'formula_id': '',
					'formula_text_from_ms': 'Imported text',
					'sequence_in_ms': 1,
					'where_in_ms_from': '1r',
					'where_in_ms_to': '1v',
					'digital_page_number': '',
					'rubric_name_from_ms': '',
					'subrubric_name_from_ms': '',
					'rubric_id': '',
					'rubric_sequence_in_the_MS': '',
					'original_or_added': '',
					'biblical_reference': '',
					'reference_to_other_items': '',
					'edition_index': '',
					'edition_subindex': '',
					'comments': '',
					'function_id': '',
					'subfunction_id': '',
					'liturgical_genre_id': '',
					'music_notation_id': '',
					'quire_id': '',
					'section_id': '',
					'subsection_id': '',
					'contributor_id': '',
					'entry_date': '',
				}
			]),
			content_type='application/json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertIn('could not resolve manuscript selector', response.json()['info'])

	def test_clla_import_accepts_manuscript_uuid_payload(self):
		# Import endpoints now require an authorised account.
		self.client.force_login(
			get_user_model().objects.create_superuser(
				'import-admin-3', 'import-admin-3@example.com', 'secret'
			)
		)
		manuscript = Manuscripts.objects.create(name='CLLA manuscript')

		response = self.client.post(
			reverse('clla_import'),
			data=json.dumps([
				{
					'manuscript_uuid': str(manuscript.uuid),
					'clla_no': 'CLLA 1',
					'liturgical_genre': 'genre',
					'dating': '',
					'dating_comment': '',
					'provenance': '',
					'provenance_comment': '',
					'comment': 'note',
				}
			]),
			content_type='application/json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['info'], 'success')
		self.assertTrue(Clla.objects.filter(manuscript_uuid=manuscript, clla_no='CLLA 1').exists())

	def test_delete_content_uuid_route_accepts_manuscript_uuid(self):
		admin_user = get_user_model().objects.create_superuser('uuid-admin', 'uuid-admin@example.com', 'secret')
		self.client.force_login(admin_user)
		manuscript = Manuscripts.objects.create(name='Delete manuscript')
		Content.objects.create(manuscript_uuid=manuscript, comments='delete me')

		response = self.client.delete(reverse('delete_content_uuid', kwargs={'manuscript_uuid': manuscript.uuid}))

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['deleted_count'], 1)
		self.assertFalse(Content.objects.filter(manuscript_uuid=manuscript).exists())

	def test_delete_content_legacy_int_route_is_unavailable(self):
		with self.assertRaises(NoReverseMatch):
			reverse('delete_content', kwargs={'manuscript_id': 1})

	def test_assign_ms_content_to_tradition_uuid_route_accepts_manuscript_uuid(self):
		admin_user = get_user_model().objects.create_superuser('uuid-admin-2', 'uuid-admin-2@example.com', 'secret')
		self.client.force_login(admin_user)
		manuscript = Manuscripts.objects.create(name='Assign manuscript')
		formula = Formulas.objects.create(co_no='F-assign', text='Assign formula')
		tradition = Traditions.objects.create(name='Assign tradition')
		Content.objects.create(manuscript_uuid=manuscript, formula_uuid=formula)

		response = self.client.post(
			reverse(
				'assign_ms_content_to_tradition_uuid',
				kwargs={'manuscript_uuid': manuscript.uuid, 'tradition_id': tradition.id},
			),
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()['added_count'], 1)
		self.assertTrue(formula.tradition.filter(pk=tradition.pk).exists())

	def test_assign_ms_content_to_tradition_legacy_int_route_is_unavailable(self):
		with self.assertRaises(NoReverseMatch):
			reverse('assign_ms_content_to_tradition', kwargs={'manuscript_id': 1, 'tradition_id': 1})

	def test_image_shadow_uuid_is_real_uuid_fk(self):
		manuscript = Manuscripts.objects.create(name='Image UUID FK manuscript')

		image = Image.objects.create(manuscript_uuid=manuscript, name='UUID image')

		self.assertEqual(image.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(image.manuscript_uuid, manuscript)

	def test_msprojects_shadow_uuids_are_real_uuid_fks(self):
		manuscript = Manuscripts.objects.create(name='MSProjects UUID FK manuscript')
		project = Projects.objects.create(name='UUID project')

		relation = MSProjects.objects.create(manuscript_uuid=manuscript, project_uuid=project)

		self.assertEqual(relation.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(relation.project_uuid_id, project.uuid)
		self.assertEqual(relation.manuscript_uuid, manuscript)
		self.assertEqual(relation.project_uuid, project)

	def test_layout_shadow_uuid_is_real_uuid_fk(self):
		manuscript = Manuscripts.objects.create(name='Layouts UUID FK manuscript')

		layout = Layouts.objects.create(manuscript_uuid=manuscript, where_in_ms_from='3r')

		self.assertEqual(layout.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(layout.manuscript_uuid, manuscript)

	def test_codicology_shadow_uuid_is_real_uuid_fk(self):
		manuscript = Manuscripts.objects.create(name='Codicology UUID FK manuscript')

		codicology = Codicology.objects.create(manuscript_uuid=manuscript)

		self.assertEqual(codicology.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(codicology.manuscript_uuid, manuscript)

	def test_condition_shadow_uuid_is_real_uuid_fk(self):
		manuscript = Manuscripts.objects.create(name='Condition UUID FK manuscript')

		condition = Condition.objects.create(manuscript_uuid=manuscript)

		self.assertEqual(condition.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(condition.manuscript_uuid, manuscript)

	def test_manuscripthands_shadow_uuid_is_real_uuid_fk(self):
		manuscript = Manuscripts.objects.create(name='Hands UUID FK manuscript')
		hand = Hands.objects.create(name='UUID FK hand')
		script = ScriptNames.objects.create(name='UUID FK script')

		relation = ManuscriptHands.objects.create(
			manuscript=manuscript,
			hand=hand,
			script_name=script,
			sequence_in_ms=1,
			where_in_ms_from='1r',
		)

		self.assertEqual(relation.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(relation.manuscript_uuid, manuscript)

	def test_provenance_shadow_uuid_is_real_uuid_fk(self):
		manuscript = Manuscripts.objects.create(name='Provenance UUID FK manuscript')

		provenance = Provenance.objects.create(manuscript_uuid=manuscript, timeline_sequence=1)

		self.assertEqual(provenance.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(provenance.manuscript_uuid, manuscript)

	def test_binding_shadow_uuid_is_real_uuid_fk(self):
		manuscript = Manuscripts.objects.create(name='Binding UUID FK manuscript')

		binding = Binding.objects.create(manuscript_uuid=manuscript)

		self.assertEqual(binding.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(binding.manuscript_uuid, manuscript)

	def test_manuscriptbibliography_shadow_uuid_is_real_uuid_fk(self):
		manuscript = Manuscripts.objects.create(name='Bibliography UUID FK manuscript')
		bibliography = Bibliography.objects.create(title='UUID FK bibliography')

		relation = ManuscriptBibliography.objects.create(manuscript_uuid=manuscript, bibliography_uuid=bibliography)

		self.assertEqual(relation.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(relation.manuscript_uuid, manuscript)

	def test_manuscriptgenres_relations_remain_uuid_backed_after_old_fk_drop(self):
		manuscript = Manuscripts.objects.create(name='Genres UUID FK manuscript')
		genre = LiturgicalGenres.objects.create(title='UUID FK liturgical genre')

		relation = ManuscriptGenres.objects.create(manuscript_uuid=manuscript, genre_uuid=genre)

		self.assertEqual(relation.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(relation.genre_uuid_id, genre.uuid)
		self.assertEqual(relation.manuscript_uuid, manuscript)
		self.assertEqual(relation.genre_uuid, genre)

	def test_calendar_shadow_uuids_are_real_uuid_fks(self):
		manuscript = Manuscripts.objects.create(name='Calendar UUID FK manuscript')
		formula = Formulas.objects.create(co_no='CAL-UUID', text='Calendar UUID formula')
		content = Content.objects.create(manuscript_uuid=manuscript, formula_uuid=formula, sequence_in_ms=1)
		rubric = RiteNames.objects.create(name='Calendar UUID rubric')
		feast_rank = FeastRanks.objects.create(name='Calendar UUID feast rank')
		time_reference = TimeReference.objects.create(
			time_description='Calendar UUID time',
			century_from=12,
			century_to=12,
			year_from=1100,
			year_to=1199,
		)
		contributor = Contributors.objects.create(initials='CAL', first_name='Cal', last_name='Contributor')

		calendar = Calendar.objects.create(
			manuscript=manuscript,
			rubric_name_standarized=rubric,
			content=content,
			feast_rank=feast_rank,
			date_of_the_addition=time_reference,
			data_contributor=contributor,
			latin_name='Kal. Ian.',
			feast_name='Circumcision',
			littera_dominicalis='A',
		)

		self.assertEqual(calendar.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(calendar.rubric_name_standarized_uuid_id, rubric.uuid)
		self.assertEqual(calendar.content_uuid_id, content.uuid)
		self.assertEqual(calendar.feast_rank_uuid_id, feast_rank.uuid)
		self.assertEqual(calendar.date_of_the_addition_uuid_id, time_reference.uuid)
		self.assertEqual(calendar.data_contributor_uuid_id, contributor.uuid)
		self.assertEqual(calendar.manuscript_uuid, manuscript)
		self.assertEqual(calendar.content_uuid, content)

	def test_content_shadow_uuids_are_real_uuid_fks(self):
		manuscript = Manuscripts.objects.create(name='Content UUID FK manuscript')
		formula = Formulas.objects.create(co_no='CNT-UUID', text='Content UUID formula')
		rubric = RiteNames.objects.create(name='Content UUID rubric')
		liturgical_genre = LiturgicalGenres.objects.create(title='Content UUID genre')
		quire = Quires.objects.create(
			manuscript=manuscript,
			sequence_of_the_quire=1,
			type_of_the_quire='binion',
			where_in_ms_from='1r',
		)
		section = Sections.objects.create(name='Content UUID section')
		subsection = Sections.objects.create(name='Content UUID subsection')
		music_notation_name = MusicNotationNames.objects.create(name='Content UUID notation')
		music_notation = ManuscriptMusicNotations.objects.create(
			manuscript=manuscript,
			music_notation_name=music_notation_name,
			sequence_in_ms=1,
			where_in_ms_from='1r',
		)
		function = ContentFunctions.objects.create(name='Content UUID function')
		subfunction = ContentFunctions.objects.create(name='Content UUID subfunction')
		contributor = Contributors.objects.create(initials='CNT', first_name='Con', last_name='Tributor')
		bibliography = Bibliography.objects.create(title='Content UUID bibliography')
		edition_index = EditionContent.objects.create(bibliography_uuid=bibliography)
		text_standarization = TextStandarization.objects.create(standard_incipit='Content UUID text')
		layer = Layer.objects.create(short_name='L1', name='Layer One')
		mass_hour = MassHour.objects.create(short_name='MH1', name='Mass Hour One')
		genre = Genre.objects.create(short_name='G1', name='Genre One')
		season_month = SeasonMonth.objects.create(short_name='SM1', name='Season Month One', kind='S')
		week = Week.objects.create(short_name='W1', name='Week One')
		day = Day.objects.create(short_name='D1', name='Day One', part='T')

		content = Content.objects.create(
			manuscript_uuid=manuscript,
			formula_uuid=formula,
			rubric_uuid=rubric,
			liturgical_genre_uuid=liturgical_genre,
			quire_uuid=quire,
			section_uuid=section,
			subsection_uuid=subsection,
			music_notation_uuid=music_notation,
			function_uuid=function,
			subfunction_uuid=subfunction,
			data_contributor_uuid=contributor,
			edition_index_uuid=edition_index,
			text_standarization_uuid=text_standarization,
			layer_uuid=layer,
			mass_hour_uuid=mass_hour,
			genre_uuid=genre,
			season_month_uuid=season_month,
			week_uuid=week,
			day_uuid=day,
			sequence_in_ms=1,
		)

		self.assertEqual(content.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(content.formula_uuid_id, formula.uuid)
		self.assertEqual(content.rubric_uuid_id, rubric.uuid)
		self.assertEqual(content.liturgical_genre_uuid_id, liturgical_genre.uuid)
		self.assertEqual(content.quire_uuid_id, quire.uuid)
		self.assertEqual(content.section_uuid_id, section.uuid)
		self.assertEqual(content.subsection_uuid_id, subsection.uuid)
		self.assertEqual(content.music_notation_uuid_id, music_notation.uuid)
		self.assertEqual(content.function_uuid_id, function.uuid)
		self.assertEqual(content.subfunction_uuid_id, subfunction.uuid)
		self.assertEqual(content.data_contributor_uuid_id, contributor.uuid)
		self.assertEqual(content.edition_index_uuid_id, edition_index.uuid)
		self.assertEqual(content.text_standarization_uuid_id, text_standarization.uuid)
		self.assertEqual(content.layer_uuid_id, layer.uuid)
		self.assertEqual(content.mass_hour_uuid_id, mass_hour.uuid)
		self.assertEqual(content.genre_uuid_id, genre.uuid)
		self.assertEqual(content.season_month_uuid_id, season_month.uuid)
		self.assertEqual(content.week_uuid_id, week.uuid)
		self.assertEqual(content.day_uuid_id, day.uuid)

	def test_decoration_shadow_uuids_are_real_uuid_fks(self):
		manuscript = Manuscripts.objects.create(name='Decoration UUID FK manuscript')
		formula = Formulas.objects.create(co_no='DEC-UUID', text='Decoration UUID formula')
		content = Content.objects.create(manuscript_uuid=manuscript, formula_uuid=formula, sequence_in_ms=1)
		feast_rank = FeastRanks.objects.create(name='Decoration UUID feast rank')
		calendar = Calendar.objects.create(
			manuscript_uuid=manuscript,
			content_uuid=content,
			feast_rank_uuid=feast_rank,
			latin_name='Kal. Feb.',
			feast_name='Purification',
			littera_dominicalis='B',
		)
		date_of_addition = TimeReference.objects.create(
			time_description='Decoration UUID time',
			century_from=13,
			century_to=13,
			year_from=1200,
			year_to=1299,
		)
		decoration_type = DecorationTypes.objects.create(name='Decoration UUID type')
		decoration_subtype = DecorationTypes.objects.create(name='Decoration UUID subtype')
		technique = DecorationTechniques.objects.create(name='Decoration UUID technique')
		rubric = RiteNames.objects.create(name='Decoration UUID rubric')
		contributor = Contributors.objects.create(initials='DEC', first_name='Dec', last_name='Contributor')

		decoration = Decoration.objects.create(
			manuscript_uuid=manuscript,
			date_of_the_addition_uuid=date_of_addition,
			content_uuid=content,
			calendar_uuid=calendar,
			decoration_type_uuid=decoration_type,
			decoration_subtype_uuid=decoration_subtype,
			technique_uuid=technique,
			rubric_name_standarized_uuid=rubric,
			data_contributor_uuid=contributor,
			where_in_ms_from='1r',
		)

		self.assertEqual(decoration.manuscript_uuid_id, manuscript.uuid)
		self.assertEqual(decoration.date_of_the_addition_uuid_id, date_of_addition.uuid)
		self.assertEqual(decoration.content_uuid_id, content.uuid)
		self.assertEqual(decoration.calendar_uuid_id, calendar.uuid)
		self.assertEqual(decoration.decoration_type_uuid_id, decoration_type.uuid)
		self.assertEqual(decoration.decoration_subtype_uuid_id, decoration_subtype.uuid)
		self.assertEqual(decoration.technique_uuid_id, technique.uuid)
		self.assertEqual(decoration.rubric_name_standarized_uuid_id, rubric.uuid)
		self.assertEqual(decoration.data_contributor_uuid_id, contributor.uuid)

	def test_decoration_detail_shadow_uuids_are_real_uuid_fks(self):
		manuscript = Manuscripts.objects.create(name='Decoration detail UUID FK manuscript')
		formula = Formulas.objects.create(co_no='DET-UUID', text='Decoration detail UUID formula')
		content = Content.objects.create(manuscript_uuid=manuscript, formula_uuid=formula, sequence_in_ms=1)
		feast_rank = FeastRanks.objects.create(name='Decoration detail feast rank')
		calendar = Calendar.objects.create(
			manuscript_uuid=manuscript,
			content_uuid=content,
			feast_rank_uuid=feast_rank,
			latin_name='Kal. Mar.',
			feast_name='Annunciation',
			littera_dominicalis='C',
		)
		decoration_type = DecorationTypes.objects.create(name='Decoration detail type')
		decoration = Decoration.objects.create(
			manuscript_uuid=manuscript,
			content_uuid=content,
			calendar_uuid=calendar,
			decoration_type_uuid=decoration_type,
			where_in_ms_from='2r',
		)
		subject = Subjects.objects.create(name='Decoration detail subject')
		colour = Colours.objects.create(name='Decoration detail colour')
		characteristics = Characteristics.objects.create(name='Decoration detail characteristics')

		decoration_subject = DecorationSubjects.objects.create(decoration_uuid=decoration, subject_uuid=subject)
		decoration_colour = DecorationColours.objects.create(decoration_uuid=decoration, colour_uuid=colour)
		decoration_characteristics = DecorationCharacteristics.objects.create(
			decoration_uuid=decoration,
			characteristics_uuid=characteristics,
		)

		self.assertEqual(decoration_subject.decoration_uuid_id, decoration.uuid)
		self.assertEqual(decoration_subject.subject_uuid_id, subject.uuid)
		self.assertEqual(decoration_colour.decoration_uuid_id, decoration.uuid)
		self.assertEqual(decoration_colour.colour_uuid_id, colour.uuid)
		self.assertEqual(decoration_characteristics.decoration_uuid_id, decoration.uuid)
		self.assertEqual(decoration_characteristics.characteristics_uuid_id, characteristics.uuid)

	def test_all_sync_shadow_uuid_fields_are_real_uuid_foreign_keys(self):
		for model_name in get_sync_model_names():
			model = apps.get_model('indexerapp', model_name)
			for field in model._meta.concrete_fields:
				if not isinstance(field, models.ForeignKey):
					continue

				shadow_name = f'{field.name}_uuid'
				try:
					shadow_field = model._meta.get_field(shadow_name)
				except Exception:
					continue

				self.assertIsInstance(shadow_field, models.ForeignKey, f'{model_name}.{shadow_name}')
				self.assertEqual(shadow_field.target_field.name, 'uuid', f'{model_name}.{shadow_name}')

class AdminUUIDLookupTests(TestCase):
	def test_layout_admin_change_view_accepts_uuid_path(self):
		admin_user = get_user_model().objects.create_superuser('uuid-admin-3', 'uuid-admin-3@example.com', 'secret')
		self.client.force_login(admin_user)
		manuscript = Manuscripts.objects.create(name='Admin UUID manuscript')
		layout = Layouts.objects.create(manuscript_uuid=manuscript, where_in_ms_from='1r')

		response = self.client.get(reverse('admin:indexerapp_layouts_change', args=[layout.uuid]))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Change layout')

	def test_layout_admin_changelist_link_uses_uuid(self):
		manuscript = Manuscripts.objects.create(name='Admin UUID changelist manuscript')
		layout = Layouts.objects.create(manuscript_uuid=manuscript, where_in_ms_from='2r')
		layouts_admin = admin.site._registry[Layouts]

		self.assertEqual(
			layouts_admin.url_for_result(layout),
			reverse('admin:indexerapp_layouts_change', args=[layout.uuid]),
		)


@override_settings(
	SITE_NAME='Liturgica Poloniae',
	ETL_ROLE='slave',
	ETL_SELF_PEER_ID='mpl',
	ETL_CANONICAL_MASTER_ID='ecatalogus',
	ETL_MAIN_MASTER_URL='https://ecatalogus.ispan.pl',
)
class MainReferenceDataReadOnlyTests(TestCase):
	"""The `main` vocabularies are curated in eCatalogus; every other instance
	receives them read-only through the ETL pull and says so when asked to edit."""

	def setUp(self):
		self.editor = get_user_model().objects.create_superuser('main-guard', 'main-guard@example.com', 'secret')
		self.client.force_login(self.editor)

	def test_formulas_import_is_refused_with_a_link_to_the_master(self):
		response = self.client.post(
			reverse('formulas_import'),
			data=json.dumps([{'text': 'Local formula'}]),
			content_type='application/json',
		)

		self.assertEqual(response.status_code, 403)
		payload = response.json()
		self.assertEqual(payload['main_master_url'], 'https://ecatalogus.ispan.pl')
		self.assertIn('https://ecatalogus.ispan.pl', payload['info'])
		self.assertFalse(Formulas.objects.filter(text='Local formula').exists())

	@override_settings(ETL_SELF_PEER_ID='ecatalogus', ETL_ROLE='master')
	def test_formulas_import_is_accepted_on_the_master(self):
		response = self.client.post(
			reverse('formulas_import'),
			data=json.dumps([{'text': 'Local formula'}]),
			content_type='application/json',
		)

		self.assertNotEqual(response.status_code, 403)
		self.assertNotIn('main_master_url', response.json())

	def test_manuscript_import_stays_open_on_a_slave(self):
		# Only the shared vocabularies are locked; manuscript data is exactly what
		# the other instances are there to produce.
		response = self.client.post(
			reverse('manuscripts_import'),
			data=json.dumps([]),
			content_type='application/json',
		)

		self.assertNotEqual(response.status_code, 403)

	def test_admin_refuses_to_add_change_or_import_main_vocabularies(self):
		request = RequestFactory().get('/admin/indexerapp/formulas/')
		request.user = self.editor
		formulas_admin = admin.site._registry[Formulas]

		self.assertFalse(formulas_admin.has_add_permission(request))
		self.assertFalse(formulas_admin.has_change_permission(request))
		self.assertFalse(formulas_admin.has_delete_permission(request))
		self.assertFalse(formulas_admin.has_import_permission(request))

	@override_settings(ETL_SELF_PEER_ID='ecatalogus', ETL_ROLE='master')
	def test_admin_edits_main_vocabularies_on_the_master(self):
		request = RequestFactory().get('/admin/indexerapp/formulas/')
		request.user = self.editor
		formulas_admin = admin.site._registry[Formulas]

		self.assertTrue(formulas_admin.has_add_permission(request))
		self.assertTrue(formulas_admin.has_change_permission(request))

	@override_settings(ETL_SELF_PEER_ID='ecatalogus', ETL_ROLE='master')
	def test_guard_narrows_django_permissions_rather_than_replacing_them(self):
		staff = get_user_model().objects.create_user('main-guard-staff', 'staff@example.com', 'secret', is_staff=True)
		request = RequestFactory().get('/admin/indexerapp/formulas/')
		request.user = staff
		formulas_admin = admin.site._registry[Formulas]

		self.assertFalse(formulas_admin.has_add_permission(request))

	def test_admin_still_edits_manuscript_models_on_a_slave(self):
		request = RequestFactory().get('/admin/indexerapp/manuscripts/')
		request.user = self.editor
		manuscripts_admin = admin.site._registry[Manuscripts]

		self.assertTrue(manuscripts_admin.has_add_permission(request))
		self.assertTrue(manuscripts_admin.has_change_permission(request))

	def test_admin_changelist_explains_where_the_vocabulary_is_edited(self):
		response = self.client.get(reverse('admin:indexerapp_formulas_changelist'))

		self.assertEqual(response.status_code, 200)
		# The message keeps its markup: the editor gets a link, not an escaped tag.
		self.assertContains(response, '<a href="https://ecatalogus.ispan.pl"')

	def test_iommi_admin_write_pages_explain_where_the_vocabulary_is_edited(self):
		response = self.client.get('/iommi-admin/indexerapp/formulas/create/')

		self.assertEqual(response.status_code, 403)
		self.assertContains(response, 'https://ecatalogus.ispan.pl', status_code=403)


@override_settings(
	SITE_NAME='MPL Limbo',
	ETL_ROLE='slave',
	ETL_SELF_PEER_ID='limbo',
	ETL_CANONICAL_MASTER_ID='ecatalogus',
	ETL_MASTER_URL='https://mpl.example.pl',
)
class AuditMainDriftCommandTests(TestCase):
	"""The audit answers "would the next pull overwrite anything here?"."""

	def _remote_payload(self, records):
		return {'models': [{'model': 'indexerapp.Type', 'results': records}]}

	def _run(self, *args):
		stdout = StringIO()
		call_command('audit_main_drift', '--json', *args, stdout=stdout)
		return json.loads(stdout.getvalue())

	def test_reports_locally_created_and_locally_edited_rows(self):
		in_sync = Type.objects.create(short_name='SYN', name='In sync')
		edited = Type.objects.create(short_name='EDT', name='Edited locally')
		local_only = Type.objects.create(short_name='NEW', name='Invented here')

		upstream_edited = _serialize_instance(edited)
		upstream_edited['name'] = 'Upstream name'

		with patch(
			'indexerapp.management.commands.audit_main_drift.fetch_remote_etl_json',
			return_value=self._remote_payload([_serialize_instance(in_sync), upstream_edited]),
		):
			report = self._run('--model', 'Type')

		entry = next(item for item in report['models'] if item['name'] == 'Type')

		self.assertEqual([row['uuid'] for row in entry['local_only']], [str(local_only.uuid)])
		self.assertEqual([row['uuid'] for row in entry['differs']], [str(edited.uuid)])
		self.assertEqual(
			[difference['field'] for difference in entry['differs'][0]['differences']],
			['name'],
		)
		self.assertEqual(entry['differs'][0]['differences'][0]['remote'], 'Upstream name')
		self.assertEqual(report['drift_row_count'], 2)

	def test_reports_nothing_when_every_row_matches_the_peer(self):
		in_sync = Type.objects.create(short_name='SYN', name='In sync')

		with patch(
			'indexerapp.management.commands.audit_main_drift.fetch_remote_etl_json',
			return_value=self._remote_payload([_serialize_instance(in_sync)]),
		):
			report = self._run('--model', 'Type')

		self.assertEqual(report['drift_row_count'], 0)
		self.assertEqual(report['peer']['url'], 'https://mpl.example.pl')

	def test_rows_the_peer_has_and_we_do_not_are_not_drift(self):
		# A row still to be pulled is normal, not evidence of local editing.
		pending = Type.objects.create(short_name='PND', name='Pending')
		remote_record = _serialize_instance(pending)
		pending.delete()

		with patch(
			'indexerapp.management.commands.audit_main_drift.fetch_remote_etl_json',
			return_value=self._remote_payload([remote_record]),
		):
			report = self._run('--model', 'Type')

		entry = next(item for item in report['models'] if item['name'] == 'Type')
		self.assertEqual(entry['missing_locally'], 1)
		self.assertEqual(report['drift_row_count'], 0)

	def test_fail_on_drift_exits_with_an_error(self):
		Type.objects.create(short_name='NEW', name='Invented here')

		with patch(
			'indexerapp.management.commands.audit_main_drift.fetch_remote_etl_json',
			return_value=self._remote_payload([]),
		):
			with self.assertRaises(CommandError):
				call_command('audit_main_drift', '--model', 'Type', '--fail-on-drift', stdout=StringIO())

	def test_local_only_mode_skips_the_peer_entirely(self):
		with patch(
			'indexerapp.management.commands.audit_main_drift.fetch_remote_etl_json'
		) as fetch_mock:
			report = self._run('--local-only', '--model', 'Type')

		fetch_mock.assert_not_called()
		self.assertIsNone(report['peer'])

	def test_flags_a_local_row_that_duplicates_an_upstream_name(self):
		upstream = Places.objects.create(country_today_eng='Germany')
		upstream_record = _serialize_instance(upstream)
		duplicate = Places.objects.create(country_today_eng='Germany')

		with patch(
			'indexerapp.management.commands.audit_main_drift.fetch_remote_etl_json',
			return_value={'models': [{'model': 'indexerapp.Places', 'results': [upstream_record]}]},
		):
			report = self._run('--model', 'Places')

		entry = next(item for item in report['models'] if item['name'] == 'Places')
		local_row = next(row for row in entry['local_only'] if row['uuid'] == str(duplicate.uuid))

		self.assertEqual([match['uuid'] for match in local_row['upstream_matches']], [str(upstream.uuid)])

	def test_flags_local_rows_that_duplicate_each_other(self):
		# Three "Germany" rows typed on three different days: nothing upstream to
		# match, but promoting all three would carry the mess into the master.
		first = Places.objects.create(country_today_eng='Germany')
		second = Places.objects.create(country_today_eng='Germany')
		solo = Places.objects.create(country_today_eng='Hungary')

		with patch(
			'indexerapp.management.commands.audit_main_drift.fetch_remote_etl_json',
			return_value={'models': []},
		):
			report = self._run('--model', 'Places')

		entry = next(item for item in report['models'] if item['name'] == 'Places')
		by_uuid = {row['uuid']: row for row in entry['local_only']}

		self.assertEqual(entry['local_duplicate_groups'], 1)
		self.assertEqual(
			[sibling['uuid'] for sibling in by_uuid[str(first.uuid)]['local_duplicates']],
			[str(second.uuid)],
		)
		self.assertEqual(by_uuid[str(first.uuid)]['duplicate_kind'], 'identical')
		self.assertEqual(by_uuid[str(solo.uuid)].get('local_duplicates'), None)

	def test_same_name_but_different_fields_is_not_treated_as_a_duplicate(self):
		# Places builds its name from three of its twenty-five columns, so two rows
		# can read alike and still hold different data. Dropping one would lose it.
		upstream = Places.objects.create(country_today_eng='Germany')
		upstream_record = _serialize_instance(upstream)
		richer = Places.objects.create(
			country_today_eng='Germany',
			region_today_eng='Bavaria',
			latitude=48.13,
		)
		upstream.delete()

		with patch(
			'indexerapp.management.commands.audit_main_drift.fetch_remote_etl_json',
			return_value={'models': [{'model': 'indexerapp.Places', 'results': [upstream_record]}]},
		):
			report = self._run('--model', 'Places')

		entry = next(item for item in report['models'] if item['name'] == 'Places')
		row = next(row for row in entry['local_only'] if row['uuid'] == str(richer.uuid))

		self.assertEqual(row['duplicate_kind'], 'name_collision')
		differing = {difference['field'] for difference in row['upstream_matches'][0]['differences']}
		self.assertEqual(differing, {'region_today_eng', 'latitude'})
		self.assertTrue(all(difference['only_local'] for difference in row['upstream_matches'][0]['differences']))

	def test_bundle_keeps_name_collisions_and_only_drops_proven_twins(self):
		upstream = Places.objects.create(country_today_eng='Germany')
		upstream_record = _serialize_instance(upstream)
		twin = Places.objects.create(country_today_eng='Germany')
		collision = Places.objects.create(country_today_eng='Germany', latitude=48.13)
		upstream.delete()

		bundle_path = os.path.join(tempfile.mkdtemp(), 'promote.json')
		with patch(
			'indexerapp.management.commands.audit_main_drift.fetch_remote_etl_json',
			return_value={'models': [{'model': 'indexerapp.Places', 'results': [upstream_record]}]},
		):
			call_command(
				'audit_main_drift',
				'--model', 'Places',
				'--export-local-only', bundle_path,
				'--skip-duplicate-candidates',
				stdout=StringIO(),
			)

		with open(bundle_path, encoding='utf-8') as handle:
			bundle = json.load(handle)

		exported = {record['uuid'] for record in bundle['models'][0]['results']}
		self.assertIn(str(collision.uuid), exported)
		self.assertNotIn(str(twin.uuid), exported)

	def test_promotion_bundle_keeps_uuids_and_can_skip_duplicates(self):
		upstream = Places.objects.create(country_today_eng='Germany')
		upstream_record = _serialize_instance(upstream)
		# Identical to the upstream row in every field, so nothing is lost by
		# leaving it out of the bundle.
		Places.objects.create(country_today_eng='Germany')
		genuinely_new = Places.objects.create(country_today_eng='Hungary')

		bundle_path = os.path.join(tempfile.mkdtemp(), 'promote.json')
		with patch(
			'indexerapp.management.commands.audit_main_drift.fetch_remote_etl_json',
			return_value={'models': [{'model': 'indexerapp.Places', 'results': [upstream_record]}]},
		):
			call_command(
				'audit_main_drift',
				'--model', 'Places',
				'--export-local-only', bundle_path,
				'--skip-duplicate-candidates',
				stdout=StringIO(),
			)

		with open(bundle_path, encoding='utf-8') as handle:
			bundle = json.load(handle)

		self.assertEqual(bundle['category'], 'main')
		exported_uuids = [record['uuid'] for record in bundle['models'][0]['results']]
		self.assertEqual(exported_uuids, [str(genuinely_new.uuid)])


class MergeMainDuplicatesCommandTests(TestCase):
	"""Folding a local twin into the canonical row, references and all."""

	def setUp(self):
		# Places carries no unique constraint and never will, so it stays the
		# table where duplicates can still appear and need folding together.
		self.canonical = Places.objects.create(country_today_eng='Germany', latitude=51.16)
		self.duplicate = Places.objects.create(country_today_eng='Germany')
		self.manuscript = Manuscripts.objects.create(
			name='Located MS', place_of_origin_uuid=self.duplicate,
		)

	def _run(self, *args):
		stdout = StringIO()
		call_command('merge_main_duplicates', '--json', *args, stdout=stdout)
		return json.loads(stdout.getvalue())

	def test_dry_run_changes_nothing(self):
		result = self._run('--pair', f'{self.duplicate.uuid}={self.canonical.uuid}')

		self.assertFalse(result['applied'])
		self.assertEqual(result['merges'][0]['reference_count'], 1)
		self.manuscript.refresh_from_db()
		self.assertEqual(self.manuscript.place_of_origin_uuid, self.duplicate)
		self.assertTrue(Places.objects.filter(pk=self.duplicate.pk).exists())

	def test_apply_repoints_references_and_deletes_the_duplicate(self):
		result = self._run('--pair', f'{self.duplicate.uuid}={self.canonical.uuid}', '--apply')

		self.assertTrue(result['applied'])
		self.manuscript.refresh_from_db()
		self.assertEqual(self.manuscript.place_of_origin_uuid, self.canonical)
		self.assertFalse(Places.objects.filter(pk=self.duplicate.pk).exists())

	def test_deleting_the_duplicate_is_recorded_for_the_etl(self):
		self._run('--pair', f'{self.duplicate.uuid}={self.canonical.uuid}', '--apply')

		self.assertTrue(
			DeletedRecord.objects.filter(
				model_label='indexerapp.Places', object_uuid=self.duplicate.uuid
			).exists()
		)

	def test_refuses_to_merge_across_tables(self):
		dating = TimeReference.objects.create(
			time_description='XII 3/4', century_from=12, century_to=12, year_from=1150, year_to=1175,
		)

		with self.assertRaises(CommandError):
			self._run('--pair', f'{self.duplicate.uuid}={dating.uuid}')

	def test_refuses_an_unknown_uuid(self):
		with self.assertRaises(CommandError):
			self._run('--pair', f'{uuid4()}={self.canonical.uuid}')


class AuditUniqueCandidatesCommandTests(TestCase):
	"""The decision sheet for where a unique constraint would hold."""

	def _run(self, *args):
		stdout = StringIO()
		call_command('audit_unique_candidates', '--json', *args, stdout=stdout)
		return json.loads(stdout.getvalue())

	def _column(self, report, model_name, field_name):
		entry = next(item for item in report if item['name'] == model_name)
		return next(column for column in entry['columns'] if column['field'] == field_name)

	def _time_reference(self, description, year_from=1150, year_to=1175):
		return TimeReference.objects.create(
			time_description=description,
			century_from=12, century_to=12, year_from=year_from, year_to=year_to,
		)

	def test_a_distinct_fully_filled_column_is_ready(self):
		self._time_reference('XII 1/4')
		self._time_reference('XII 2/4')
		self._time_reference('XII 3/4')

		column = self._column(self._run('--model', 'TimeReference'), 'TimeReference', 'time_description')

		self.assertEqual(column['verdict'], 'ready')
		self.assertEqual(column['duplicate_groups'], 0)
		self.assertTrue(column['feasible'])

	def test_a_duplicated_value_blocks_the_constraint_and_is_listed(self):
		# latin_keywords is one of the two columns deliberately left unconstrained,
		# so it is still a place where duplicates can be observed.
		Ceremony.objects.create(name='A', latin_keywords='commune sanctorum')
		Ceremony.objects.create(name='B', latin_keywords='commune sanctorum')
		Ceremony.objects.create(name='C', latin_keywords='vigilia unius apostoli')

		column = self._column(self._run('--model', 'Ceremony'), 'Ceremony', 'latin_keywords')

		self.assertEqual(column['verdict'], 'needs-cleanup')
		self.assertEqual(column['duplicate_groups'], 1)
		self.assertEqual(column['duplicate_rows'], 2)
		self.assertEqual(column['examples'][0], {'value': 'commune sanctorum', 'count': 2})

	def test_a_column_that_repeats_by_design_is_reported_as_categorical(self):
		# "Poland" over and over is the data being right, not duplicated. The
		# ratio test only applies once the table is big enough to mean anything.
		for index in range(24):
			Places.objects.create(country_today_eng='Poland', city_today_eng=f'City {index}')

		column = self._column(self._run('--model', 'Places'), 'Places', 'country_today_eng')

		self.assertEqual(column['verdict'], 'categorical')
		self.assertLess(column['distinct_ratio'], 0.9)

	def test_a_text_column_cannot_carry_a_plain_unique_constraint(self):
		Formulas.objects.create(text='Te igitur clementissime Pater')

		column = self._column(self._run('--model', 'Formulas'), 'Formulas', 'text')

		self.assertEqual(column['verdict'], 'not-indexable')
		self.assertFalse(column['feasible'])
		self.assertIn('prefix index', column['reason'])

	def test_empty_strings_block_the_constraint_even_without_duplicates(self):
		# A unique index tolerates many NULLs but not many empty strings.
		Ceremony.objects.create(name='A', latin_keywords='commune sanctorum')
		Ceremony.objects.create(name='B', latin_keywords='')
		Ceremony.objects.create(name='C', latin_keywords='')

		column = self._column(
			self._run('--model', 'Ceremony', '--min-fill', '0'),
			'Ceremony', 'latin_keywords',
		)

		self.assertEqual(column['blanks'], 2)
		self.assertEqual(column['verdict'], 'needs-cleanup')


class MainVocabularyUniquenessTests(TestCase):
		"""The constraints that stop a third "XII 3/4" from ever being typed in."""

		def test_a_duplicate_name_is_refused_by_the_database(self):
			RiteNames.objects.create(name='Ad complendum')

			with self.assertRaises(IntegrityError):
				with transaction.atomic():
					RiteNames.objects.create(name='Ad complendum')

		def test_a_duplicate_reaches_the_editor_as_a_validation_error(self):
			# Django validates constraints during full_clean, so the admin shows a
			# form error instead of a 500 from the IntegrityError.
			TimeReference.objects.create(
				time_description='XII 3/4', century_from=12, century_to=12, year_from=1150, year_to=1175,
			)
			duplicate = TimeReference(
				time_description='XII 3/4', century_from=12, century_to=12, year_from=0, year_to=0,
			)

			with self.assertRaises(ValidationError):
				duplicate.full_clean()

		def test_both_columns_of_a_two_constraint_model_are_covered(self):
			Type.objects.create(short_name='A', name='Alpha')

			with self.assertRaises(IntegrityError):
				with transaction.atomic():
					Type.objects.create(short_name='A', name='Beta')

			with self.assertRaises(IntegrityError):
				with transaction.atomic():
					Type.objects.create(short_name='B', name='Alpha')

		def test_nulls_still_repeat_freely(self):
			# A unique index tolerates many NULLs, which is what keeps optional
			# columns like these usable at all.
			TextStandarization.objects.create(usu_id=None, standard_incipit=None)
			TextStandarization.objects.create(usu_id=None, standard_incipit=None)

			self.assertEqual(TextStandarization.objects.filter(usu_id__isnull=True).count(), 2)

		def test_every_surveyed_ready_column_actually_carries_a_constraint(self):
			# Guards the list against a model being edited later and quietly losing
			# its constraint.
			expected = {
				('DecorationTypes', 'name'), ('DecorationTechniques', 'name'), ('Characteristics', 'name'),
				('Subjects', 'name'), ('Colours', 'name'), ('Colours', 'rgb'), ('FeastRanks', 'name'),
				('Sections', 'name'), ('ContentFunctions', 'name'), ('TimeReference', 'time_description'),
				('LiturgicalGenres', 'title'), ('ScriptNames', 'name'), ('Projects', 'name'),
				('MusicNotationNames', 'name'), ('BindingTypes', 'name'), ('BindingStyles', 'name'),
				('BindingMaterials', 'name'), ('BindingDecorationTypes', 'name'), ('BindingComponents', 'name'),
				('Traditions', 'name'), ('RiteNames', 'name'), ('Type', 'short_name'), ('Type', 'name'),
				('SeasonMonth', 'short_name'), ('SeasonMonth', 'name'), ('Week', 'short_name'), ('Week', 'name'),
				('Day', 'short_name'), ('Day', 'name'), ('MassHour', 'short_name'), ('MassHour', 'name'),
				('Layer', 'short_name'), ('Layer', 'name'), ('Genre', 'short_name'), ('Genre', 'name'),
				('Topic', 'name'), ('Ceremony', 'name'), ('TextStandarization', 'usu_id'),
				('TextStandarization', 'standard_incipit'),
			}

			found = set()
			for model in apps.get_app_config('indexerapp').get_models():
				for constraint in model._meta.constraints:
					fields = getattr(constraint, 'fields', ())
					if len(fields) == 1:
						found.add((model.__name__, fields[0]))

			self.assertEqual(expected - found, set())


class AnonymousAssistantTests(TestCase):
	"""The AI assistant is login-only unless the instance enables anonymous use."""

	def setUp(self):
		patcher = patch('indexerapp.views.threading.Thread')
		self.thread = patcher.start()
		self.addCleanup(patcher.stop)

	def _start(self, client=None, q='how many manuscripts?'):
		return (client or self.client).get('/assistant/start/', {'q': q, 'project_id': 1})

	def test_anonymous_is_redirected_to_login_by_default(self):
		response = self._start()

		self.assertEqual(response.status_code, 302)
		self.assertFalse(AIQuery.objects.exists())

	@override_settings(AI_ASSISTANT_ANONYMOUS=True)
	def test_anonymous_question_is_stored_under_a_service_account_that_cannot_log_in(self):
		response = self._start()

		self.assertEqual(response.status_code, 200)
		data = response.json()
		query = AIQuery.objects.get(id=data['query_id'])
		self.assertEqual(query.user.username, 'anonymous_assistant')
		self.assertFalse(query.user.is_active)
		self.assertFalse(query.user.has_usable_password())
		self.thread.assert_called_once()

	@override_settings(AI_ASSISTANT_ANONYMOUS=True)
	def test_anonymous_can_poll_status_without_a_token(self):
		first = self._start().json()

		ok = self.client.get(f"/assistant/status/{first['query_id']}/")

		self.assertEqual(ok.status_code, 200)
		self.assertEqual(ok.json()['status'], 'pending')

	@override_settings(AI_ASSISTANT_ANONYMOUS=True, AI_ASSISTANT_ANONYMOUS_MAX_PER_HOUR=2)
	def test_anonymous_questions_are_rate_limited(self):
		self.assertEqual(self._start().status_code, 200)
		self.assertEqual(self._start().status_code, 200)

		response = self._start()

		self.assertEqual(response.status_code, 429)
		self.assertIn('error', response.json())
		self.assertEqual(AIQuery.objects.count(), 2)

	@override_settings(AI_ASSISTANT_ANONYMOUS=True)
	def test_anonymous_cannot_read_a_logged_in_users_query(self):
		user = get_user_model().objects.create_user('alice', password='pw')
		query = AIQuery.objects.create(user=user, question='private', status='completed')

		response = self.client.get(f'/assistant/status/{query.id}/')

		self.assertEqual(response.status_code, 404)

	@override_settings(AI_ASSISTANT_ANONYMOUS=True)
	def test_logged_in_user_still_owns_their_queries(self):
		user = get_user_model().objects.create_user('alice', password='pw')
		self.client.force_login(user)

		data = self._start().json()

		self.assertNotIn('token', data)
		query = AIQuery.objects.get(id=data['query_id'])
		self.assertEqual(query.user, user)
		self.assertEqual(self.client.get(f"/assistant/status/{data['query_id']}/").status_code, 200)


class AssistantPromptTests(TestCase):
	"""The assistant's prompt describes only the tables that hold data."""

	def setUp(self):
		ai_tools_common._schema_cache = None
		self.addCleanup(setattr, ai_tools_common, '_schema_cache', None)
		Manuscripts.objects.create(name='Albi 4')

	def _blocks(self):
		schema = ai_tools_common.get_schema_description()
		return {block.splitlines()[0]: block for block in schema.split('\n\n')}

	def test_empty_tables_and_foreign_keys_into_them_are_left_out(self):
		self.assertFalse(ScriptNames.objects.exists())

		blocks = self._blocks()

		self.assertIn('TABLE manuscripts', blocks)
		self.assertNotIn('TABLE quires', blocks)
		self.assertNotIn('main_script_uuid', blocks['TABLE manuscripts'])
		self.assertIn('  name: varchar(255)', blocks['TABLE manuscripts'])

	def test_a_table_that_gets_data_appears_after_the_cache_is_rebuilt(self):
		self.assertNotIn('TABLE quires', self._blocks())
		Quires.objects.create(manuscript_uuid=Manuscripts.objects.get(), sequence_of_the_quire=1)

		ai_tools_common._schema_cache = None

		self.assertIn('TABLE quires', self._blocks())

	def test_visitor_emails_are_never_shown(self):
		ImproveOurDataEntry.objects.create(name='x', ms_signature='y', email='a@b.c', message='z')

		self.assertNotIn('improveourdataentry', ai_tools_common.get_schema_description())
		with self.assertRaises(Exception):
			ai_tools_common.check_sql_is_safe('SELECT `email` FROM `indexerapp_improveourdataentry`')

	@override_settings(AI_ASSISTANT_PROMPT_NOTES='Gamber numbers are in `indexerapp_clla`.')
	def test_instance_notes_are_added_and_notes_on_empty_tables_dropped(self):
		prompt = ai_tools_common.build_instructions(0, 15, 5)

		self.assertIn('About this catalogue:\n\nGamber numbers are in `indexerapp_clla`.', prompt)
		self.assertNotIn('`hands` table', prompt)

	@override_settings(AI_ASSISTANT_PROMPT_NOTES='')
	def test_no_instance_section_without_notes(self):
		self.assertNotIn('About this catalogue', ai_tools_common.build_instructions(0, 15, 5))


class ImproveOurDataFormTests(TestCase):
	"""The captcha form is public and may be posted from a UI hosted on another site."""

	def test_post_without_csrf_token_succeeds_with_a_valid_captcha(self):
		from captcha.models import CaptchaStore
		from indexerapp.models import ImproveOurDataEntry

		client = self.client_class(enforce_csrf_checks=True)
		key = client.get('/improve_our_data/').json()['captcha_key']
		answer = CaptchaStore.objects.get(hashkey=key).response

		response = client.post(
			'/improve_our_data/',
			data=json.dumps({'name': 'A', 'email': 'a@b.c', 'ms_signature': 'S', 'message': 'm', 'captcha': answer, 'captcha_key': key}),
			content_type='application/json',
		)

		self.assertEqual(response.status_code, 200)
		self.assertTrue(response.json()['success'])
		self.assertEqual(ImproveOurDataEntry.objects.filter(name='A').count(), 1)

	def test_wrong_captcha_is_rejected(self):
		client = self.client_class(enforce_csrf_checks=True)
		key = client.get('/improve_our_data/').json()['captcha_key']

		response = client.post(
			'/improve_our_data/',
			data=json.dumps({'name': 'A', 'email': 'a@b.c', 'ms_signature': 'S', 'message': 'm', 'captcha': 'definitely-wrong', 'captcha_key': key}),
			content_type='application/json',
		)

		self.assertEqual(response.status_code, 400)


CANTUS_TSV_HEADER = 'function_name\taction\tparent_function\tcantus_codes\tn_codes\n'


@override_settings(ETL_ALLOW_MAIN_EDITS=True)
class CantusFunctionCodesTests(TestCase):
	"""ContentFunctions.cantus_codes and the import_cantus_functions command."""

	def setUp(self):
		self.antiphon = ContentFunctions.objects.create(name='Antiphon')
		self.introit = ContentFunctions.objects.create(name='Introit')

	def write_tsv(self, *rows):
		handle = tempfile.NamedTemporaryFile('w', suffix='.tsv', delete=False, encoding='utf-8')
		handle.write(CANTUS_TSV_HEADER)
		for row in rows:
			handle.write('\t'.join(row) + '\n')
		handle.close()
		self.addCleanup(os.unlink, handle.name)
		return handle.name

	def run_import(self, path, *args):
		out = StringIO()
		call_command('import_cantus_functions', path, *args, stdout=out)
		return out.getvalue()

	# -- model validation ---------------------------------------------

	def test_one_function_may_hold_two_codes(self):
		self.antiphon.cantus_codes = ' A , ANT '
		self.antiphon.full_clean()
		self.antiphon.save()

		self.antiphon.refresh_from_db()
		self.assertEqual(self.antiphon.cantus_codes, 'A,ANT')
		self.assertEqual(ContentFunctions.split_cantus_codes(self.antiphon.cantus_codes), ['A', 'ANT'])

	def test_codes_differing_only_in_case_are_distinct(self):
		gradual = ContentFunctions.objects.create(name='Gradual', cantus_codes='Gr')
		other = ContentFunctions(name='Other', cantus_codes='GR')

		other.full_clean()

		self.assertEqual(gradual.cantus_codes, 'Gr')
		self.assertEqual(other.cantus_codes, 'GR')

	def test_code_already_held_by_another_function_is_rejected(self):
		self.antiphon.cantus_codes = 'A,ANT'
		self.antiphon.save()
		self.introit.cantus_codes = 'In,ANT'

		with self.assertRaises(ValidationError) as caught:
			self.introit.full_clean()

		self.assertIn('cantus_codes', caught.exception.message_dict)
		self.assertIn('Antiphon', caught.exception.message_dict['cantus_codes'][0])

	def test_admin_import_resource_applies_the_code_rule(self):
		from indexerapp.resources import ContentFunctionsResource

		self.antiphon.cantus_codes = 'A'
		self.antiphon.save()
		self.introit.cantus_codes = 'A'

		with self.assertRaises(ValidationError):
			ContentFunctionsResource().validate_instance(self.introit)

	def test_cantus_codes_are_published_in_the_dictionary_and_etl_payload(self):
		self.antiphon.cantus_codes = 'A,ANT'
		self.antiphon.save()

		self.assertEqual(_serialize_instance(self.antiphon)['cantus_codes'], 'A,ANT')
		response = self.client.get('/api/v1/dictionaries/content-functions/', {'search': 'ANT'})
		self.assertEqual(response.status_code, 200, response.content)
		self.assertEqual(
			[(row['name'], row['cantus_codes']) for row in response.json()['results']],
			[('Antiphon', 'A,ANT')],
		)

	# -- import command -----------------------------------------------

	def test_parents_are_created_before_children(self):
		# Children listed first on purpose: the file order must not matter.
		path = self.write_tsv(
			('Canticle verse (Hispanic rite)', 'CREATE', 'Canticle verse', 'CaVH', '1'),
			('Canticle verse', 'CREATE', 'Canticle', 'CaV', '1'),
			('Canticle', 'CREATE', '', 'Ca', '1'),
			('Invitatory antiphon', 'CREATE', 'Antiphon', 'I', '1'),
		)

		self.run_import(path)

		canticle = ContentFunctions.objects.get(name='Canticle')
		verse = ContentFunctions.objects.get(name='Canticle verse')
		hispanic = ContentFunctions.objects.get(name='Canticle verse (Hispanic rite)')
		self.assertIsNone(canticle.parent_function_uuid)
		self.assertEqual(verse.parent_function_uuid, canticle)
		self.assertEqual(hispanic.parent_function_uuid, verse)
		self.assertEqual(hispanic.cantus_codes, 'CaVH')
		self.assertIsNotNone(hispanic.uuid)
		self.assertEqual(ContentFunctions.objects.get(name='Invitatory antiphon').parent_function_uuid, self.antiphon)

	def test_update_fills_codes_only_and_matches_case_insensitively(self):
		path = self.write_tsv(('antiphon', 'UPDATE (exists)', '', 'A,ANT', '2'))

		output = self.run_import(path)

		self.antiphon.refresh_from_db()
		self.assertEqual(self.antiphon.name, 'Antiphon')
		self.assertIsNone(self.antiphon.parent_function_uuid)
		self.assertEqual(self.antiphon.cantus_codes, 'A,ANT')
		self.assertIn('different case', output)

	def test_unmatched_update_aborts_the_whole_import(self):
		path = self.write_tsv(
			('Canticle', 'CREATE', '', 'Ca', '1'),
			('Prosula', 'UPDATE (exists)', '', 'Psl', '1'),
		)

		with self.assertRaises(CommandError):
			self.run_import(path)

		self.assertFalse(ContentFunctions.objects.filter(name='Canticle').exists())
		self.assertFalse(ContentFunctions.objects.filter(name__iexact='Prosula').exists())

	def test_code_given_to_two_functions_is_an_error(self):
		path = self.write_tsv(
			('Antiphon', 'UPDATE (exists)', '', 'A,ANT', '2'),
			('Introit', 'UPDATE (exists)', '', 'In,ANT', '2'),
		)

		with self.assertRaises(CommandError):
			self.run_import(path)

		self.assertEqual(ContentFunctions.objects.exclude(cantus_codes__isnull=True).count(), 0)

	def test_code_already_held_in_the_database_is_an_error(self):
		ContentFunctions.objects.filter(pk=self.introit.pk).update(cantus_codes='A')
		path = self.write_tsv(('Antiphon', 'UPDATE (exists)', '', 'A,ANT', '2'))

		with self.assertRaises(CommandError):
			self.run_import(path)

		self.antiphon.refresh_from_db()
		self.assertIsNone(self.antiphon.cantus_codes)

	def test_create_colliding_with_an_existing_name_is_refused(self):
		path = self.write_tsv(('INTROIT', 'CREATE', '', 'In', '1'))

		with self.assertRaises(CommandError):
			self.run_import(path)

		self.assertEqual(ContentFunctions.objects.filter(name__iexact='introit').count(), 1)
		self.introit.refresh_from_db()
		self.assertIsNone(self.introit.cantus_codes)

	def test_technical_cantus_codes_are_refused(self):
		path = self.write_tsv(('Unknown', 'CREATE', '', '[?]', '1'))

		with self.assertRaises(CommandError):
			self.run_import(path)

		self.assertFalse(ContentFunctions.objects.filter(name='Unknown').exists())

	def test_dry_run_writes_nothing(self):
		path = self.write_tsv(
			('Canticle', 'CREATE', '', 'Ca', '1'),
			('Antiphon', 'UPDATE (exists)', '', 'A,ANT', '2'),
		)
		before = list(ContentFunctions.objects.order_by('pk').values_list('name', 'cantus_codes', 'entry_date'))

		output = self.run_import(path, '--dry-run')

		self.assertEqual(
			list(ContentFunctions.objects.order_by('pk').values_list('name', 'cantus_codes', 'entry_date')),
			before,
		)
		self.assertIn('Would create: 1', output)
		self.assertIn('Would update cantus_codes: 1', output)

	def test_second_run_is_a_no_op(self):
		path = self.write_tsv(
			('Canticle', 'CREATE', '', 'Ca', '1'),
			('Canticle verse', 'CREATE', 'Canticle', 'CaV', '1'),
			('Antiphon', 'UPDATE (exists)', '', 'A,ANT', '2'),
		)
		self.run_import(path)
		uuids = dict(ContentFunctions.objects.values_list('name', 'uuid'))

		output = self.run_import(path)

		self.assertIn('Unchanged (already imported): 3', output)
		self.assertEqual(dict(ContentFunctions.objects.values_list('name', 'uuid')), uuids)

	@override_settings(ETL_ALLOW_MAIN_EDITS=False)
	def test_writing_is_refused_where_main_data_is_read_only(self):
		path = self.write_tsv(('Canticle', 'CREATE', '', 'Ca', '1'))

		with self.assertRaises(CommandError):
			self.run_import(path)
		self.run_import(path, '--dry-run')

		self.assertFalse(ContentFunctions.objects.filter(name='Canticle').exists())


RITE_PLAN_COLUMNS = (
	'action', 'cantus_feast_code', 'target_name_cantus', 'ecatalogus_uuid', 'ecatalogus_legacy_id',
	'ecatalogus_current_name', 'name_changes', 'similarity', 'description_en', 'feast_date', 'alt_names', 'note',
)


@override_settings(ETL_ALLOW_MAIN_EDITS=True)
class CantusRiteNamesImportTests(TestCase):
	"""RiteNames.cantus_feast_code and the import_cantus_rite_names command."""

	def setUp(self):
		self.alexius = RiteNames.objects.create(name='Alexius')
		self.paganos = RiteNames.objects.create(name='contra paganos')

	def write_plan(self, *rows):
		handle = tempfile.NamedTemporaryFile('w', suffix='.tsv', delete=False, encoding='utf-8', newline='')
		writer = csv.DictWriter(handle, fieldnames=RITE_PLAN_COLUMNS, delimiter='\t')
		writer.writeheader()
		for row in rows:
			writer.writerow({column: row.get(column, '') for column in RITE_PLAN_COLUMNS})
		handle.close()
		self.addCleanup(os.unlink, handle.name)
		return handle.name

	def update_row(self, rite, code, target, action='UPDATE_RENAME', current=None, **extra):
		return {
			'action': action, 'cantus_feast_code': code, 'target_name_cantus': target,
			'ecatalogus_uuid': str(rite.uuid), 'ecatalogus_legacy_id': str(rite.pk),
			'ecatalogus_current_name': rite.name if current is None else current, **extra,
		}

	def run_import(self, path, *args):
		out = StringIO()
		call_command('import_cantus_rite_names', path, *args, stdout=out)
		return out.getvalue()

	def test_dry_run_is_the_default_and_writes_nothing(self):
		path = self.write_plan(
			{'action': 'CREATE', 'cantus_feast_code': '14073000', 'target_name_cantus': 'Abdonis, Sennis'},
			self.update_row(self.paganos, '16059000', 'Contra paganos'),
		)
		before = list(RiteNames.objects.order_by('pk').values_list('name', 'cantus_feast_code', 'entry_date'))

		output = self.run_import(path)

		self.assertEqual(list(RiteNames.objects.order_by('pk').values_list('name', 'cantus_feast_code', 'entry_date')), before)
		self.assertIn('Created:                     1', output)
		self.assertIn('Renamed:                     1', output)

	def test_create_cleans_description_and_keeps_name_verbatim(self):
		path = self.write_plan({
			'action': 'CREATE', 'cantus_feast_code': '14070830', 'target_name_cantus': 'LOCAL:Annae,Zutfania',
			'description_en': '<p class="x">\n    Anne &amp; Joachim,&nbsp;parents\n</p>',
		})

		self.run_import(path, '--apply')

		rite = RiteNames.objects.get(cantus_feast_code='14070830')
		self.assertEqual(rite.name, 'LOCAL:Annae,Zutfania')
		self.assertEqual(rite.english_translation, 'Anne & Joachim, parents')
		self.assertIsNotNone(rite.uuid)
		self.assertIsNone(rite.section_uuid)
		self.assertIsNone(rite.votive)

	def test_long_description_is_shortened_to_the_column(self):
		path = self.write_plan({
			'action': 'CREATE', 'cantus_feast_code': '14053140', 'target_name_cantus': 'Mechthildis Diessensis',
			'description_en': 'word ' * 200,
		})

		output = self.run_import(path, '--apply')

		translation = RiteNames.objects.get(cantus_feast_code='14053140').english_translation
		self.assertLessEqual(len(translation), 512)
		self.assertTrue(translation.endswith('…'))
		self.assertIn('english_translation shortened (1)', output)

	def test_update_renames_and_does_not_overwrite_translation(self):
		RiteNames.objects.filter(pk=self.paganos.pk).update(english_translation='Against pagans')
		path = self.write_plan(self.update_row(self.paganos, '16059000', 'Contra paganos', description_en='Other text'))

		self.run_import(path, '--apply')

		self.paganos.refresh_from_db()
		self.assertEqual(self.paganos.name, 'Contra paganos')
		self.assertEqual(self.paganos.cantus_feast_code, '16059000')
		self.assertEqual(self.paganos.english_translation, 'Against pagans')

	def test_update_with_a_different_current_name_is_skipped(self):
		path = self.write_plan(self.update_row(self.paganos, '16059000', 'Contra paganos', current='contra persecutores'))

		output = self.run_import(path, '--apply')

		self.paganos.refresh_from_db()
		self.assertEqual(self.paganos.name, 'contra paganos')
		self.assertIsNone(self.paganos.cantus_feast_code)
		self.assertIn('Current name does not match the plan (1)', output)

	def test_update_with_unknown_uuid_is_skipped(self):
		row = self.update_row(self.paganos, '16059000', 'Contra paganos')
		row['ecatalogus_uuid'] = str(uuid4())

		output = self.run_import(self.write_plan(row), '--apply')

		self.assertIn('No rite with the given uuid (1)', output)
		self.assertFalse(RiteNames.objects.filter(cantus_feast_code='16059000').exists())

	def test_create_colliding_with_existing_name_is_skipped(self):
		path = self.write_plan({'action': 'CREATE', 'cantus_feast_code': '14071700', 'target_name_cantus': 'ALEXIUS'})

		output = self.run_import(path, '--apply')

		self.assertEqual(RiteNames.objects.filter(name__iexact='alexius').count(), 1)
		self.assertIn('Name collision (1)', output)

	def test_rename_onto_another_rites_name_is_skipped(self):
		path = self.write_plan(self.update_row(self.paganos, '16059000', 'alexius'))

		self.run_import(path, '--apply')

		self.paganos.refresh_from_db()
		self.assertEqual(self.paganos.name, 'contra paganos')

	def test_code_held_by_another_rite_is_a_conflict(self):
		RiteNames.objects.filter(pk=self.alexius.pk).update(cantus_feast_code='16059000')
		path = self.write_plan(self.update_row(self.paganos, '16059000', 'Contra paganos'))

		output = self.run_import(path, '--apply')

		self.assertIn('Cantus code conflict (1)', output)
		self.paganos.refresh_from_db()
		self.assertEqual(self.paganos.name, 'contra paganos')

	def test_review_update_needs_confirmation(self):
		path = self.write_plan(self.update_row(
			self.alexius, '14071700', 'Alexis', action='REVIEW_UPDATE',
			note='similar to an existing rite name - check manually',
		))

		output = self.run_import(path, '--apply', '--output-dir', tempfile.mkdtemp())
		self.alexius.refresh_from_db()
		self.assertEqual(self.alexius.name, 'Alexius')
		self.assertIn('Skipped REVIEW_UPDATE:       1', output)

		confirmed = tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False, encoding='utf-8')
		confirmed.write('# approved\n14071700\n')
		confirmed.close()
		self.addCleanup(os.unlink, confirmed.name)
		self.run_import(path, '--apply', '--confirmed', confirmed.name)

		self.alexius.refresh_from_db()
		self.assertEqual(self.alexius.name, 'Alexis')
		self.assertEqual(self.alexius.cantus_feast_code, '14071700')

	def test_review_update_without_similarity_note_is_applied(self):
		path = self.write_plan(self.update_row(self.alexius, '14071700', 'Alexis', action='REVIEW_UPDATE'))

		self.run_import(path, '--apply', '--output-dir', tempfile.mkdtemp())

		self.alexius.refresh_from_db()
		self.assertEqual((self.alexius.name, self.alexius.cantus_feast_code), ('Alexis', '14071700'))

	def test_result_and_review_files_and_temp_codes_and_duplicates(self):
		directory = tempfile.mkdtemp()
		dup = 'duplicate inside Cantus after normalisation: '
		path = self.write_plan(
			{'action': 'CREATE', 'cantus_feast_code': 'temp0027', 'target_name_cantus': 'Fugae in Aegyptum',
			 'note': dup + '15041004', 'description_en': 'Flight'},
			{'action': 'CREATE', 'cantus_feast_code': '15041004', 'target_name_cantus': 'Fugae in Aegyptum',
			 'note': dup + 'temp0027'},
			{'action': 'CREATE', 'cantus_feast_code': 'temp0100', 'target_name_cantus': 'Nova'},
			self.update_row(self.paganos, '16059000', 'Contra paganos', action='REVIEW_UPDATE',
							note='similar to an existing rite name - check manually'),
			{'action': 'SKIP_TECHNICAL', 'cantus_feast_code': '00000000', 'target_name_cantus': '[Lacuna]'},
		)

		self.run_import(path, '--apply', '--output-dir', directory)
		self.run_import(path, '--apply', '--output-dir', directory)  # idempotent

		self.assertEqual(RiteNames.objects.filter(name='Fugae in Aegyptum').count(), 1)
		fugae = RiteNames.objects.get(name='Fugae in Aegyptum')
		self.assertEqual(fugae.cantus_feast_code, '15041004')
		self.assertFalse(RiteNames.objects.filter(cantus_feast_code__startswith='temp').exists())
		self.assertEqual(RiteNames.objects.filter(name='Nova').count(), 1)
		with open(os.path.join(directory, 'rite_names_import_result.tsv'), newline='', encoding='utf-8') as handle:
			result = {r['cantus_feast_code']: r for r in csv.DictReader(handle, delimiter='\t')}
		self.assertEqual(set(result), {'temp0027', '15041004', 'temp0100', '16059000'})
		self.assertEqual(result['temp0027']['ecatalogus_uuid'], str(fugae.uuid))
		self.assertEqual(result['15041004']['ecatalogus_uuid'], str(fugae.uuid))
		self.assertEqual(result['temp0027']['status'], 'duplicate_of_15041004')
		self.assertEqual(result['temp0100']['status'], 'unchanged')
		self.assertEqual(result['16059000']['ecatalogus_uuid'], '')
		with open(os.path.join(directory, 'rite_names_skipped_review.tsv'), newline='', encoding='utf-8') as handle:
			skipped = list(csv.DictReader(handle, delimiter='\t'))
		self.assertEqual([r['cantus_feast_code'] for r in skipped], ['16059000'])

	def test_truncated_translation_is_replaced_but_hand_edit_is_kept(self):
		RiteNames.objects.filter(pk=self.alexius.pk).update(english_translation='Alexius of Ro…')
		RiteNames.objects.filter(pk=self.paganos.pk).update(english_translation='My own text')
		path = self.write_plan(
			self.update_row(self.alexius, '14071700', 'Alexius', description_en='Alexius of Rome, confessor'),
			self.update_row(self.paganos, '16059000', 'contra paganos', description_en='Against pagans'),
		)

		self.run_import(path, '--apply', '--output-dir', tempfile.mkdtemp())

		self.alexius.refresh_from_db()
		self.paganos.refresh_from_db()
		self.assertEqual(self.alexius.english_translation, 'Alexius of Rome, confessor')
		self.assertEqual(self.paganos.english_translation, 'My own text')

	def test_second_run_changes_nothing(self):
		path = self.write_plan(
			{'action': 'CREATE', 'cantus_feast_code': '14073000', 'target_name_cantus': 'Abdonis, Sennis'},
			self.update_row(self.paganos, '16059000', 'Contra paganos'),
			{'action': 'SKIP_TECHNICAL', 'cantus_feast_code': '00000000', 'target_name_cantus': '[Lacuna]'},
		)
		self.run_import(path, '--apply')
		snapshot = list(RiteNames.objects.order_by('pk').values_list('pk', 'name', 'cantus_feast_code'))

		output = self.run_import(path, '--apply')

		self.assertEqual(list(RiteNames.objects.order_by('pk').values_list('pk', 'name', 'cantus_feast_code')), snapshot)
		self.assertIn('Unchanged (already applied): 2', output)
		self.assertFalse(RiteNames.objects.filter(name='[Lacuna]').exists())

	def test_same_name_twice_in_the_file_creates_one_rite(self):
		path = self.write_plan(
			{'action': 'CREATE', 'cantus_feast_code': 'temp0027', 'target_name_cantus': 'Fugae D. N. J. C. in Aegyptum'},
			{'action': 'CREATE', 'cantus_feast_code': '15041004', 'target_name_cantus': 'Fugae D. N. J. C. in Aegyptum'},
		)

		output = self.run_import(path, '--apply')

		self.assertEqual(RiteNames.objects.filter(name='Fugae D. N. J. C. in Aegyptum').count(), 1)
		self.assertIn('Name collision (1)', output)

	def test_accent_only_difference_is_reported_not_fatal(self):
		RiteNames.objects.create(name='Cecília')
		path = self.write_plan(
			{'action': 'CREATE', 'cantus_feast_code': '1', 'target_name_cantus': 'Cecilia'},
			{'action': 'CREATE', 'cantus_feast_code': '2', 'target_name_cantus': 'Agatha nova'},
		)

		self.run_import(path, '--apply')

		self.assertTrue(RiteNames.objects.filter(cantus_feast_code='2').exists())
		# Whether "Cecilia" clashes depends on the column collation; either way the rest is written.
		self.assertLessEqual(RiteNames.objects.filter(name__iexact='Cecilia').count(), 2)

	def test_verified_pair_merged_by_an_earlier_plan_is_undone(self):
		benedicta = RiteNames.objects.create(
			name='Benedicti', cantus_feast_code='14032100',
			uuid=build_deterministic_sync_uuid('indexerapp.RiteNames', 688),
		)
		path = self.write_plan({'action': 'CREATE', 'cantus_feast_code': '14032100', 'target_name_cantus': 'Benedicti'})

		output = self.run_import(path, '--apply')

		benedicta.refresh_from_db()
		self.assertEqual(benedicta.name, 'Benedicta')
		self.assertIsNone(benedicta.cantus_feast_code)
		created = RiteNames.objects.get(cantus_feast_code='14032100')
		self.assertNotEqual(created.pk, benedicta.pk)
		self.assertIn('name restored from "Benedicti"', output)

	def test_names_only_renames_without_touching_anything_else(self):
		RiteNames.objects.filter(pk=self.alexius.pk).update(english_translation='Alexis of Rome')
		other = RiteNames.objects.create(name='Silvester', cantus_feast_code='14123100')
		path = self.write_plan(
			self.update_row(self.alexius, '14071700', 'Alexis', description_en='Other text'),
			self.update_row(other, '14123100', 'Silvestri'),
			{'action': 'CREATE', 'cantus_feast_code': '14073000', 'target_name_cantus': 'Abdonis, Sennis'},
		)
		count = RiteNames.objects.count()

		output = self.run_import(path, '--names-only', '--apply', '--output-dir', tempfile.mkdtemp())

		self.alexius.refresh_from_db()
		other.refresh_from_db()
		self.assertEqual(self.alexius.name, 'Alexis')
		self.assertEqual(self.alexius.cantus_feast_code, '14071700')
		self.assertEqual(self.alexius.english_translation, 'Alexis of Rome')
		self.assertEqual(other.name, 'Silvestri')
		self.assertEqual(RiteNames.objects.count(), count)  # the CREATE row is refused, not created
		self.assertIn("'Alexius' -> 'Alexis'", output)
		self.assertIn('Skipped with error:          1', output)

	def test_names_only_keeps_existing_code_and_never_stores_temp_codes(self):
		coded = RiteNames.objects.create(name='Ludger', cantus_feast_code='14032600')
		path = self.write_plan(
			self.update_row(coded, '99999999', 'Ludgeri'),  # different code: the stored one stays
			self.update_row(self.paganos, 'temp0091', 'Missa contra paganos'),
		)

		self.run_import(path, '--names-only', '--apply', '--output-dir', tempfile.mkdtemp())

		coded.refresh_from_db()
		self.paganos.refresh_from_db()
		self.assertEqual((coded.name, coded.cantus_feast_code), ('Ludgeri', '14032600'))
		self.assertEqual((self.paganos.name, self.paganos.cantus_feast_code), ('Missa contra paganos', None))

	def test_names_only_is_idempotent_and_writes_the_result_file(self):
		path = self.write_plan(self.update_row(self.alexius, '14071700', 'Alexis'))
		out_dir = tempfile.mkdtemp()

		self.run_import(path, '--names-only', '--apply', '--output-dir', out_dir)
		second = self.run_import(path, '--names-only', '--apply', '--output-dir', out_dir)

		self.assertIn('Renamed:                     0', second)
		self.assertIn('Unchanged (already applied): 1', second)
		with open(os.path.join(out_dir, 'rite_names_02d_result.tsv'), encoding='utf-8', newline='') as handle:
			rows = list(csv.DictReader(handle, delimiter='\t'))
		self.assertEqual(rows[0]['old_name'], 'Alexis')  # second run: already renamed
		self.assertEqual(rows[0]['new_name'], 'Alexis')
		self.assertEqual(rows[0]['status'], 'unchanged')

	def test_names_only_reports_collision_and_manual_change(self):
		RiteNames.objects.create(name='Adversus paganos')
		path = self.write_plan(
			self.update_row(self.paganos, '16059000', 'Adversus paganos'),
			self.update_row(self.alexius, '14071700', 'Alexis', current='Alexius (old)'),
		)

		output = self.run_import(path, '--names-only', '--apply', '--output-dir', tempfile.mkdtemp())

		self.paganos.refresh_from_db()
		self.alexius.refresh_from_db()
		self.assertEqual(self.paganos.name, 'contra paganos')
		self.assertEqual(self.alexius.name, 'Alexius')
		self.assertIn('Skipped with error:          2', output)

	def test_names_only_dry_run_writes_nothing(self):
		path = self.write_plan(self.update_row(self.alexius, '14071700', 'Alexis'))
		out_dir = tempfile.mkdtemp()

		output = self.run_import(path, '--names-only', '--output-dir', out_dir)

		self.alexius.refresh_from_db()
		self.assertEqual((self.alexius.name, self.alexius.cantus_feast_code), ('Alexius', None))
		self.assertIn("'Alexius' -> 'Alexis'", output)
		self.assertEqual(os.listdir(out_dir), [])

	@override_settings(ETL_ALLOW_MAIN_EDITS=False)
	def test_apply_is_refused_where_main_data_is_read_only(self):
		path = self.write_plan({'action': 'CREATE', 'cantus_feast_code': '14073000', 'target_name_cantus': 'Abdonis, Sennis'})

		with self.assertRaises(CommandError):
			self.run_import(path, '--apply')
		self.run_import(path)

		self.assertFalse(RiteNames.objects.filter(cantus_feast_code='14073000').exists())

	def test_dictionary_publishes_cantus_feast_code(self):
		RiteNames.objects.filter(pk=self.paganos.pk).update(cantus_feast_code='16059000')

		response = self.client.get('/api/v1/dictionaries/rite-names/', {'search': '16059000'})

		self.assertEqual(response.status_code, 200, response.content)
		self.assertEqual([row['cantus_feast_code'] for row in response.json()['results']], ['16059000'])


class DigitalPagesLogicTests(SimpleTestCase):
	def test_label_position_foliation(self):
		from indexerapp import digital_pages as dp

		self.assertEqual(dp.label_position('1r', dp.MODE_FOLIATION), 1)
		self.assertEqual(dp.label_position('7v', dp.MODE_FOLIATION), 14)
		self.assertEqual(dp.label_position('8r', dp.MODE_FOLIATION), 15)
		self.assertEqual(dp.label_position('f. 7v', dp.MODE_FOLIATION), 14)
		self.assertEqual(dp.label_position('7.2', dp.MODE_FOLIATION), 14)
		self.assertEqual(dp.label_position('7v (0018)', dp.MODE_FOLIATION), 14)
		self.assertEqual(dp.label_position('104', dp.MODE_FOLIATION), 207)  # quire start = recto
		self.assertIsNone(dp.label_position('Ir', dp.MODE_FOLIATION))
		self.assertIsNone(dp.label_position('12a', dp.MODE_FOLIATION))
		self.assertIsNone(dp.label_position('', dp.MODE_FOLIATION))
		self.assertEqual(dp.label_position('p. 12', dp.MODE_PAGINATION), 12)
		self.assertIsNone(dp.label_position('7v', dp.MODE_PAGINATION))

	def test_single_anchor_counts_both_ways(self):
		from indexerapp import digital_pages as dp

		mapper = dp.build_mapper([{'where': '7v', 'dpn': 24}], dp.MODE_FOLIATION)
		self.assertEqual(mapper('7v')[0], 24)
		self.assertEqual(mapper('8r')[0], 25)
		self.assertEqual(mapper('1r')[0], 11)
		self.assertEqual(mapper('151v')[0], 312)

	def test_second_anchor_takes_over_from_its_leaf(self):
		from indexerapp import digital_pages as dp

		# colour chart inserted after 10v
		mapper = dp.build_mapper([{'where': '1r', 'dpn': 3}, {'where': '11r', 'dpn': 24}], dp.MODE_FOLIATION)
		self.assertEqual(mapper('10v')[0], 22)
		self.assertEqual(mapper('11r')[0], 24)
		self.assertEqual(mapper('12r')[0], 26)

	def test_exact_anchor_for_unparsable_reference(self):
		from indexerapp import digital_pages as dp

		mapper = dp.build_mapper([{'where': 'plat supérieur', 'dpn': 1}, {'where': '1r', 'dpn': 5}], dp.MODE_FOLIATION)
		self.assertEqual(mapper('plat supérieur'), (1, 'anchor'))
		self.assertEqual(mapper('Ir'), (None, 'unparsed'))

	def test_inconsistent_anchors_are_refused(self):
		from indexerapp import digital_pages as dp

		with self.assertRaises(dp.AnchorError):
			dp.build_mapper([{'where': '7v', 'dpn': 24}, {'where': '9r', 'dpn': 20}], dp.MODE_FOLIATION)
		with self.assertRaises(dp.AnchorError):
			dp.build_mapper([{'where': '7v', 'dpn': 0}], dp.MODE_FOLIATION)


class DigitalPageAssignViewTests(TestCase):
	def setUp(self):
		self.manuscript = Manuscripts.objects.create(
			name='Digital pages manuscript', display_as_main=True, foliation_or_pagination='FOLIATION'
		)
		self.c1 = Content.objects.create(manuscript_uuid=self.manuscript, where_in_ms_from='7v', sequence_in_ms=1)
		self.c2 = Content.objects.create(manuscript_uuid=self.manuscript, where_in_ms_from='8r', sequence_in_ms=2)
		self.c3 = Content.objects.create(
			manuscript_uuid=self.manuscript, where_in_ms_from='9r', sequence_in_ms=3, digital_page_number=99
		)
		self.layout = Layouts.objects.create(manuscript_uuid=self.manuscript, where_in_ms_from='1r', where_in_ms_to='6v')
		self.user = get_user_model().objects.create_superuser(username='dp-admin', password='Secret123!pass')

	def _post(self, payload):
		return self.client.post(reverse('digital_pages'), data=json.dumps(payload), content_type='application/json')

	def _payload(self, **extra):
		payload = {
			'manuscript_uuid': str(self.manuscript.uuid),
			'mode': 'foliation',
			'anchors': [{'where': '7v', 'dpn': 24}],
			'tables': ['content', 'layouts'],
		}
		payload.update(extra)
		return payload

	def test_requires_authentication(self):
		response = self.client.get(reverse('digital_pages'), {'overview': 1})
		self.assertEqual(response.status_code, 401)

	def test_simulation_writes_nothing(self):
		self.client.force_login(self.user)
		response = self._post(self._payload(action='simulate'))
		self.assertEqual(response.status_code, 200)
		data = response.json()
		by_where = {r['where_from']: r for r in data['rows']}
		self.assertEqual(by_where['8r']['new_dpn'], 25)
		self.assertEqual(by_where['9r']['status'], 'keep')
		self.assertEqual(by_where['1r']['new_dpn'], 11)
		self.c1.refresh_from_db()
		self.assertIsNone(self.c1.digital_page_number)

	def test_apply_fills_empty_keeps_existing_and_restores(self):
		self.client.force_login(self.user)
		self.assertEqual(self._post(self._payload(action='apply')).status_code, 400)  # confirm missing

		response = self._post(self._payload(action='apply', confirm=True))
		self.assertEqual(response.status_code, 200)
		data = response.json()
		self.assertEqual(data['written'], 3)
		for obj, expected in ((self.c1, 24), (self.c2, 25), (self.c3, 99), (self.layout, 11)):
			obj.refresh_from_db()
			self.assertEqual(obj.digital_page_number, expected)

		# saving the layout again must not wipe the page (no Content row on 1r)
		self.layout.comments = 'checked'
		self.layout.save()
		self.layout.refresh_from_db()
		self.assertEqual(self.layout.digital_page_number, 11)

		response = self._post({'action': 'restore', 'manuscript_uuid': str(self.manuscript.uuid), 'previous': data['previous']})
		self.assertEqual(response.json()['restored'], 3)
		self.c1.refresh_from_db()
		self.layout.refresh_from_db()
		self.assertIsNone(self.c1.digital_page_number)
		self.assertIsNone(self.layout.digital_page_number)

	def test_overwrite_replaces_existing(self):
		self.client.force_login(self.user)
		self._post(self._payload(action='apply', confirm=True, overwrite=True))
		self.c3.refresh_from_db()
		self.assertEqual(self.c3.digital_page_number, 27)

	def test_overview_lists_missing(self):
		self.client.force_login(self.user)
		data = self.client.get(reverse('digital_pages'), {'overview': 1}).json()
		entry = next(m for m in data['manuscripts'] if m['uuid'] == str(self.manuscript.uuid))
		self.assertEqual(entry['with_where'], 4)
		self.assertEqual(entry['with_dpn'], 1)


@override_settings(ETL_ROLE='master', ETL_SELF_PEER_ID='ecatalogus', ETL_CANONICAL_MASTER_ID='ecatalogus')
class CsvImportTests(TestCase):
	"""The Data import page: spec-driven CSV import (indexerapp.csv_import)."""

	def setUp(self):
		self.user = get_user_model().objects.create_superuser('csv-import', 'csv-import@example.com', 'secret')
		self.client.force_login(self.user)
		self.contributor = Contributors.objects.create(first_name='Ada', last_name='Importer')
		self.manuscript = Manuscripts.objects.create(name='Import target')
		self.collecta = ContentFunctions.objects.create(name='Collecta')

	def post(self, url_name, rows, **options):
		response = self.client.post(
			reverse(url_name), data=json.dumps({'rows': rows, **options}), content_type='application/json',
		)
		self.assertEqual(response.status_code, 200)
		return response.json()

	def content_rows(self, *rows):
		return [{'where_in_ms_from': '1r', 'formula_text_from_ms': 'text', **row} for row in rows]

	def test_spec_and_template_describe_the_same_columns(self):
		spec = self.client.get(reverse('import_spec')).json()
		content = next(table for table in spec['tables'] if table['key'] == 'Content')
		template = self.client.get(reverse('import_template', kwargs={'table': 'Content'})).content.decode()

		self.assertEqual(template.strip().split(','), [col['name'] for col in content['columns']])
		self.assertTrue(content['needs_manuscript'])
		self.assertIn('ORIGINAL', next(c for c in content['columns'] if c['name'] == 'original_or_added')['choices'])
		self.assertEqual(self.client.get(reverse('import_template', kwargs={'table': 'Nope'})).status_code, 404)

	def test_content_import_resolves_names_and_attributes_the_contributor(self):
		result = self.post('content_import', self.content_rows(
			{'function_id': 'collecta', 'rubric_sequence': '3', 'original_or_added': 'added', 'proper_texts': 'yes'},
		), manuscript_uuid=str(self.manuscript.uuid), contributor=str(self.contributor.uuid))

		self.assertEqual(result['info'], 'success', result)
		row = Content.objects.get(manuscript_uuid=self.manuscript)
		self.assertEqual(row.function_uuid_id, self.collecta.uuid)
		self.assertEqual(row.rubric_sequence, 3)  # legacy column name of the old sample file
		self.assertEqual(row.original_or_added, 'ADDED')
		self.assertTrue(row.proper_texts)
		self.assertEqual(row.data_contributor_uuid_id, self.contributor.uuid)

	def test_content_import_is_all_or_nothing_and_reports_every_bad_row(self):
		result = self.post('content_import', self.content_rows(
			{'function_id': 'Collecta'},
			{'function_id': 'No such function'},
			{'sequence_in_ms': 'x'},
		), manuscript_uuid=str(self.manuscript.uuid))

		self.assertTrue(result['info'].startswith('error'))
		self.assertEqual(len(result['errors']), 2)
		self.assertIn('row 2', result['errors'][0])
		self.assertIn('row 3', result['errors'][1])
		self.assertFalse(Content.objects.filter(manuscript_uuid=self.manuscript).exists())

	def test_dry_run_checks_without_writing(self):
		result = self.post('content_import', self.content_rows({}, {}), manuscript_uuid=str(self.manuscript.uuid), dry_run=True)

		self.assertEqual(result['info'], 'success')
		self.assertEqual(result['created'], 2)
		self.assertFalse(Content.objects.filter(manuscript_uuid=self.manuscript).exists())

	def test_music_notation_is_added_to_the_manuscript_once(self):
		MusicNotationNames.objects.create(name='Gothic notation')
		self.post('content_import', self.content_rows(
			{'music_notation_id': 'Gothic notation'}, {'music_notation_id': 'gothic notation'},
		), manuscript_uuid=str(self.manuscript.uuid))

		notations = ManuscriptMusicNotations.objects.filter(manuscript_uuid=self.manuscript)
		self.assertEqual(notations.count(), 1)
		self.assertEqual(Content.objects.filter(music_notation_uuid=notations.get()).count(), 2)

	def test_exported_file_can_be_edited_and_imported_back_as_an_update(self):
		bibliography = Bibliography.objects.create(title='Edition', shortname='GrH')
		edition = EditionContent.objects.create(bibliography_uuid=bibliography, feast_rubric_sequence=12, subsequence=1, page=5)
		original = Content.objects.create(
			manuscript_uuid=self.manuscript, where_in_ms_from='2v', formula_text='old',
			function_uuid=self.collecta, edition_index_uuid=edition,
		)

		export = self.client.get(reverse('content_csv_export_uuid', kwargs={'manuscript_uuid': self.manuscript.uuid}))
		rows = list(csv.DictReader(StringIO(export.content.decode())))
		rows[0]['formula_text_from_ms'] = 'new'

		result = self.post('content_import', rows, manuscript_uuid=str(self.manuscript.uuid), use_uuids=True)

		self.assertEqual((result['info'], result['created'], result['updated']), ('success', 0, 1), result)
		original.refresh_from_db()
		self.assertEqual(original.formula_text, 'new')
		self.assertEqual(original.edition_index_uuid_id, edition.uuid)
		self.assertEqual(original.function_uuid_id, self.collecta.uuid)
		self.assertEqual(Content.objects.filter(manuscript_uuid=self.manuscript).count(), 1)

	def test_update_refuses_a_row_of_another_manuscript(self):
		other = Content.objects.create(manuscript_uuid=Manuscripts.objects.create(name='Other'), where_in_ms_from='1r')

		result = self.post('content_import', self.content_rows({'uuid': str(other.uuid)}),
			manuscript_uuid=str(self.manuscript.uuid), use_uuids=True)

		self.assertIn('belongs to another manuscript', result['errors'][0])

	def test_manuscripts_import_stores_lookups_as_uuid_relations(self):
		dating = TimeReference.objects.create(time_description='XV in', century_from=15, century_to=15, year_from=1400, year_to=1425)
		place = Places.objects.create(repository_today_eng='Jagiellonian Library')
		script = ScriptNames.objects.create(name='Gothic textualis')

		result = self.post('manuscripts_import', [{
			'name': 'Imported codex', 'dating': 'xv in', 'contemporary_repository_place': 'Jagiellonian Library',
			'main_script': 'Gothic textualis', 'decorated': 'yes', 'foliation_or_pagination': 'foliation',
			'how_many_quires': '12', 'id': '999',
		}], contributor=str(self.contributor.uuid))

		self.assertEqual(result['info'], 'success', result)
		ms = Manuscripts.objects.get(name='Imported codex')
		self.assertNotEqual(ms.pk, 999)  # ids from the file never overwrite existing manuscripts
		self.assertEqual(ms.dating_uuid_id, dating.uuid)
		self.assertEqual(ms.contemporary_repository_place_uuid_id, place.uuid)
		self.assertEqual(ms.main_script_uuid_id, script.uuid)
		self.assertEqual(ms.foliation_or_pagination, 'FOLIATION')
		self.assertTrue(ms.decorated)
		self.assertEqual(ms.data_contributor_uuid_id, self.contributor.uuid)

	def test_edition_content_and_rite_names_imports_store_uuid_relations(self):
		bibliography = Bibliography.objects.create(title='Edition', shortname='GrH')
		section = Sections.objects.create(name='Sanctoral')

		edition = self.post('editioncontent_import', [{'bibliography_id': 'GrH', 'feast_rubric_sequence': '1.5', 'function': 'Collecta'}])
		rites = self.post('ritenames_import', [{'name': 'Spiritus Sanctus', 'section': 'sanctoral', 'votive': 'no'}])

		self.assertEqual((edition['info'], rites['info']), ('success', 'success'), (edition, rites))
		entry = EditionContent.objects.get(bibliography_uuid=bibliography)
		self.assertEqual(entry.function_uuid_id, self.collecta.uuid)
		rite = RiteNames.objects.get(name='Spiritus Sanctus')
		self.assertEqual(rite.section_uuid_id, section.uuid)
		self.assertFalse(rite.votive)

	def test_text_longer_than_the_column_is_reported(self):
		result = self.post('content_import', self.content_rows({'biblical_reference': 'x' * 40}),
			manuscript_uuid=str(self.manuscript.uuid))

		self.assertIn('too long', result['errors'][0])

	# -- export of every table attached to a manuscript

	def export_rows(self, table):
		response = self.client.get(reverse('table_csv_export_uuid', kwargs={'table': table, 'manuscript_uuid': self.manuscript.uuid}))
		self.assertEqual(response.status_code, 200)
		return list(csv.DictReader(StringIO(response.content.decode('utf-8-sig'))))

	def test_every_table_of_a_manuscript_is_exportable_with_its_template_header(self):
		from indexerapp import csv_import

		for spec in csv_import.TABLES.values():
			if not spec.exportable:
				continue
			response = self.client.get(reverse('table_csv_export_uuid', kwargs={'table': spec.key, 'manuscript_uuid': self.manuscript.uuid}))
			self.assertEqual(response.status_code, 200, spec.key)
			header = response.content.decode('utf-8-sig').splitlines()[0]
			self.assertEqual(header, csv_import.template_csv(spec).strip(), spec.key)
		self.assertEqual(self.client.get(reverse('table_csv_export_uuid', kwargs={'table': 'Formulas', 'manuscript_uuid': self.manuscript.uuid})).status_code, 404)

	def test_calendar_export_can_be_edited_and_imported_back_as_an_update(self):
		rank = FeastRanks.objects.create(name='feast')
		rite = RiteNames.objects.create(name='Nativitas Domini')
		entry = Calendar.objects.create(
			manuscript_uuid=self.manuscript, where_in_ms_from='1r', month=12, day=25, latin_name='VIII kal. Ian.',
			feast_name='Nativitas', feast_rank_uuid=rank, rubric_name_standarized_uuid=rite, rubricated=True,
			littera_dominicalis='b', aureus_numerus=3,
		)
		Calendar.objects.create(manuscript_uuid=Manuscripts.objects.create(name='Other'), latin_name='x', feast_name='x', littera_dominicalis='a')

		rows = self.export_rows('Calendar')

		self.assertEqual(len(rows), 1)
		self.assertEqual((rows[0]['feast_rank'], rows[0]['rubric_name_standarized'], rows[0]['rubricated']), ('feast', 'Nativitas Domini', 'yes'))
		self.assertNotIn('aureus_numerus_roman', rows[0])
		rows[0]['feast_name'] = 'Nativitas Domini nostri'
		rows[0]['rubricated'] = 'no'

		result = self.client.post(
			reverse('table_import', kwargs={'table': 'Calendar'}),
			data=json.dumps({'rows': rows, 'manuscript_uuid': str(self.manuscript.uuid), 'contributor': str(self.contributor.uuid), 'use_uuids': True}),
			content_type='application/json').json()

		self.assertEqual((result['info'], result['created'], result['updated']), ('success', 0, 1), result)
		entry.refresh_from_db()
		self.assertEqual((entry.feast_name, entry.rubricated, entry.feast_rank_uuid_id, entry.aureus_numerus_roman), ('Nativitas Domini nostri', False, rank.uuid, 'III'))
		self.assertEqual(Calendar.objects.filter(manuscript_uuid=self.manuscript).count(), 1)

	def test_quires_are_exported_in_order_and_required_columns_are_checked(self):
		Quires.objects.create(manuscript_uuid=self.manuscript, sequence_of_the_quire=2, type_of_the_quire='binion', where_in_ms_from='9r')
		Quires.objects.create(manuscript_uuid=self.manuscript, sequence_of_the_quire=1, type_of_the_quire='quaternion', where_in_ms_from='1r')

		rows = self.export_rows('Quires')
		self.assertEqual([row['sequence_of_the_quire'] for row in rows], ['1', '2'])

		response = self.client.post(reverse('table_import', kwargs={'table': 'Quires'}), data=json.dumps({
			'rows': [{'where_in_ms_from': '17r', 'type_of_the_quire': 'ternion'}],
			'manuscript_uuid': str(self.manuscript.uuid), 'contributor': str(self.contributor.uuid),
		}), content_type='application/json')
		self.assertIn('sequence_of_the_quire', response.json()['errors'][0])

	def test_an_ambiguous_name_is_exported_as_uuid(self):
		plain = DecorationTypes.objects.create(name='Initials')
		# A name made of digits is read back as a legacy id first - here the id of "Initials".
		numeric = DecorationTypes.objects.create(name=str(plain.pk))
		Decoration.objects.create(manuscript_uuid=self.manuscript, where_in_ms_from='1r', decoration_type_uuid=plain)
		Decoration.objects.create(manuscript_uuid=self.manuscript, where_in_ms_from='2r', decoration_type_uuid=numeric)

		rows = self.export_rows('Decoration')

		self.assertEqual(rows[0]['decoration_type'], 'Initials')
		self.assertEqual(rows[1]['decoration_type'], str(numeric.uuid))

	def test_generic_import_endpoint_only_serves_tables_of_a_manuscript(self):
		self.assertEqual(self.client.post(reverse('table_import', kwargs={'table': 'Formulas'}), data='[]', content_type='application/json').status_code, 404)
		self.client.logout()
		self.assertEqual(self.client.post(reverse('table_import', kwargs={'table': 'Calendar'}), data='[]', content_type='application/json').status_code, 401)


class AdminListFilterTests(TestCase):
	"""Sidebar filters of the admin change lists (indexerapp.admin_filters / admin_filter_sets)."""

	def setUp(self):
		self.client.force_login(get_user_model().objects.create_superuser('filters', 'filters@example.com', 'secret'))
		self.early = TimeReference.objects.create(time_description='XI', century_from=11, century_to=11, year_from=1001, year_to=1100)
		self.late = TimeReference.objects.create(time_description='XV', century_from=15, century_to=15, year_from=1401, year_to=1500)
		self.script = ScriptNames.objects.create(name='Caroline minuscule')
		self.ms_early = Manuscripts.objects.create(name='Early codex', dating_uuid=self.early, decorated=True, how_many_quires=10)
		self.ms_late = Manuscripts.objects.create(name='Late codex', dating_uuid=self.late, decorated=False, how_many_quires=30)
		ManuscriptHands.objects.create(manuscript_uuid=self.ms_early, script_name_uuid=self.script, sequence_in_ms=1, is_main_text=True)
		ManuscriptHands.objects.create(manuscript_uuid=self.ms_early, script_name_uuid=self.script, sequence_in_ms=2, is_main_text=True)

	def names(self, **params):
		response = self.client.get(reverse('admin:indexerapp_manuscripts_changelist'), params)
		self.assertEqual(response.status_code, 200)
		return sorted(ms.name for ms in response.context['cl'].result_list)

	def test_every_registered_filter_set_renders(self):
		from indexerapp.admin_filter_sets import FILTERS

		for model in FILTERS:
			response = self.client.get(reverse(f'admin:indexerapp_{model._meta.model_name}_changelist'))
			self.assertEqual(response.status_code, 200, model.__name__)

	def test_manuscripts_filters_combine(self):
		self.assertEqual(self.names(f_dating_uuid_century_min='10', f_dating_uuid_century_max='12'), ['Early codex'])
		self.assertEqual(self.names(f_dating_uuid_year_min='1450'), ['Late codex'])
		self.assertEqual(self.names(f_how_many_quires_min='20'), ['Late codex'])
		self.assertEqual(self.names(f_decorated='no'), ['Late codex'])
		self.assertEqual(self.names(f_id=f'{self.ms_late.pk}, 999990-999999'), ['Late codex'])
		self.assertEqual(self.names(f_name='early'), ['Early codex'])

	def test_lookup_through_a_reverse_relation_does_not_duplicate_rows(self):
		self.assertEqual(self.names(f_ms_hands_script_name_uuid=str(self.script.uuid)), ['Early codex'])
		self.assertEqual(self.names(f_n_main_hands_min='2'), ['Early codex'])
		self.assertEqual(self.names(f_ms_hands_script_name_uuid=f'{self.script.uuid},not-a-uuid', f_decorated='no'), [])

	def test_select2_lookup_returns_uuids_and_needs_staff(self):
		url = reverse('admin-filter-lookup', kwargs={'app_label': 'indexerapp', 'model_name': 'scriptnames'})
		data = self.client.get(url, {'term': 'carol'}).json()
		self.assertEqual(data['results'], [{'id': str(self.script.uuid), 'text': 'Caroline minuscule'}])
		self.client.logout()
		self.assertEqual(self.client.get(url).status_code, 302)

	def test_manuscripts_filter_and_search_by_doi(self):
		self.ms_early.doi = '10.12345/early'
		self.ms_early.save()
		self.assertEqual(self.names(f_has_doi='yes'), ['Early codex'])
		self.assertEqual(self.names(f_has_doi='no'), ['Late codex'])
		self.assertEqual(self.names(f_doi='12345/ear'), ['Early codex'])
		self.assertEqual(self.names(q='10.12345/early'), ['Early codex'])

	def test_formulas_can_be_found_by_id(self):
		formula = Formulas.objects.create(id=4242, co_no='12', text='Deus qui')
		response = self.client.get(reverse('admin:indexerapp_formulas_changelist'), {'q': '4242'})
		self.assertEqual(list(response.context['cl'].result_list), [formula])
		response = self.client.get(reverse('admin:indexerapp_formulas_changelist'), {'f_id': '4240-4250'})
		self.assertEqual(list(response.context['cl'].result_list), [formula])


class ManuscriptDoiTests(TestCase):
	"""DOI of a published manuscript description: stored bare, unique, searchable."""

	def setUp(self):
		self.user = get_user_model().objects.create_superuser('doi-admin', 'doi@example.com', 'secret')
		self.client.force_login(self.user)

	def test_normalize_doi_strips_link_and_prefix(self):
		from indexerapp.models import doi_url, normalize_doi

		self.assertEqual(normalize_doi(' https://doi.org/10.1234/abc '), '10.1234/abc')
		self.assertEqual(normalize_doi('http://dx.doi.org/10.1234/abc'), '10.1234/abc')
		self.assertEqual(normalize_doi('DOI: 10.1234/abc'), '10.1234/abc')
		self.assertIsNone(normalize_doi('   '))
		self.assertEqual(doi_url('10.1234/abc'), 'https://doi.org/10.1234/abc')
		self.assertIsNone(doi_url(''))

	def test_blank_dois_do_not_clash_on_unique(self):
		Manuscripts.objects.create(name='A', doi='')
		Manuscripts.objects.create(name='B', doi='')
		self.assertEqual(Manuscripts.objects.filter(doi__isnull=True).count(), 2)

	def test_admin_form_accepts_link_and_rejects_garbage(self):
		from indexerapp.admin import ManuscriptsForm

		form = ManuscriptsForm(data={'name': 'Codex', 'doi': 'https://doi.org/10.1234/codex', 'sync_status': 'in_preparation'})
		self.assertTrue(form.is_valid(), form.errors)
		self.assertEqual(form.cleaned_data['doi'], '10.1234/codex')

		form = ManuscriptsForm(data={'name': 'Codex 2', 'doi': 'not a doi', 'sync_status': 'in_preparation'})
		self.assertFalse(form.is_valid())
		self.assertIn('doi', form.errors)

	def test_csv_import_normalises_and_validates_doi(self):
		def post(rows):
			response = self.client.post(
				reverse('manuscripts_import'), data=json.dumps({'rows': rows}), content_type='application/json',
			)
			self.assertEqual(response.status_code, 200)
			return response.json()

		result = post([{'name': 'Imported', 'doi': 'https://doi.org/10.1234/imported'}])
		self.assertEqual(result['info'], 'success', result)
		self.assertEqual(Manuscripts.objects.get(name='Imported').doi, '10.1234/imported')

		result = post([{'name': 'Broken', 'doi': 'nope'}])
		self.assertTrue(result['info'].startswith('error'), result)
		self.assertFalse(Manuscripts.objects.filter(name='Broken').exists())

	def test_public_list_filters_and_searches_by_doi(self):
		with_doi = Manuscripts.objects.create(name='With', doi='10.1234/with', display_as_main=True)
		Manuscripts.objects.create(name='Without', display_as_main=True)
		url = reverse('manuscripts-list')

		def names(**params):
			response = self.client.get(url, {'format': 'json', **params})
			self.assertEqual(response.status_code, 200)
			payload = response.json()
			rows = payload.get('data', payload.get('results', payload))
			return sorted(row['name'] for row in rows)

		self.assertEqual(names(has_doi_true='true'), ['With'])
		self.assertEqual(names(has_doi_false='true'), ['Without'])
		self.assertEqual(names(has_doi_true='true', has_doi_false='true'), ['With', 'Without'])
		self.assertEqual(names(**{'search[value]': 'https://doi.org/10.1234/with'}), ['With'])
		self.assertEqual(names(has_doi_true='true')[0], with_doi.name)

	def test_ms_info_and_tei_expose_doi(self):
		ms = Manuscripts.objects.create(name='Published', doi='10.1234/pub', display_as_main=True)

		info = self.client.get(reverse('ms_info'), {'manuscript_uuid': str(ms.uuid)}).json()
		self.assertEqual(info['manuscript']['doi'], '10.1234/pub')

		tei = self.client.get('/manuscript_tei/', {'manuscript_uuid': str(ms.uuid)}).content.decode()
		self.assertIn('<idno type="DOI">10.1234/pub</idno>', tei)


class EcllaPublicFilterTests(TestCase):
	"""Filters of the public eCLLA manuscripts page (anonymous visitors, utf8mb4_bin columns)."""

	def setUp(self):
		self.vercelli_place = Places.objects.create(city_today_local_language='Vercelli', repository_today_local_language='Biblioteca Capitolare')
		self.verona_place = Places.objects.create(city_today_local_language='Verona', repository_today_local_language='Biblioteca Capitolare')
		self.ms_a = Manuscripts.objects.create(name='Vercelli, Biblioteca Capitolare, CLV', display_as_main=True,
			contemporary_repository_place_uuid=self.vercelli_place, form_of_an_item='C')
		self.ms_b = Manuscripts.objects.create(name='Karlsruhe, Cod. Aug. perg. 253', display_as_main=True, form_of_an_item='F')
		self.dating = TimeReference.objects.create(time_description='VII 2/2', century_from=7, century_to=7, year_from=651, year_to=700)
		self.clla_a = Clla.objects.create(manuscript_uuid=self.ms_a, clla_no='1', liturgical_genre='Sacramentaria gallicana')
		self.clla_b = Clla.objects.create(manuscript_uuid=self.ms_b, clla_no='204', liturgical_genre='Sacramentaria Gallicana',
			provenance='France', dating_uuid=self.dating)

	def _list(self, **params):
		response = self.client.get(reverse('manuscripts-list'), {'format': 'datatables', 'length': 50, **params})
		self.assertEqual(response.status_code, 200)
		return {row['uuid'] for row in response.json()['data']}

	@override_settings(PUBLIC_READ=True)
	def test_name_autocomplete_answers_anonymous_visitors_on_a_public_instance(self):
		response = self.client.get(reverse('manuscripts-autocomplete-main'), {'q': 'Vercelli'})
		self.assertEqual([r['text'] for r in response.json()['results']], ['Vercelli, Biblioteca Capitolare, CLV'])

	@override_settings(PUBLIC_READ=False)
	def test_name_autocomplete_stays_closed_to_anonymous_visitors_elsewhere(self):
		response = self.client.get(reverse('manuscripts-autocomplete-main'), {'q': 'Vercelli'})
		self.assertEqual(response.json()['results'], [])

	def test_clla_genre_filter_ignores_letter_case(self):
		expected = {str(self.ms_a.uuid), str(self.ms_b.uuid)}
		self.assertEqual(self._list(clla_liturgical_genre_select='Sacramentaria Gallicana'), expected)
		self.assertEqual(self._list(clla_liturgical_genre_select='Sacramentaria gallicana'), expected)
		self.assertEqual(self._list(clla_provenance_place_select='france'), {str(self.ms_b.uuid)})

	def test_clla_genre_autocomplete_lists_one_entry_per_spelling(self):
		response = self.client.get(reverse('clla-liturgical-genre-autocomplete'), {'q': 'gallicana'})
		self.assertEqual(len(response.json()['results']), 1)

	def test_repository_city_filter_and_autocomplete_ignore_letter_case(self):
		self.assertEqual(self._list(contemporary_repository_place_city='vercelli'), {str(self.ms_a.uuid)})
		response = self.client.get(reverse('ms-contemporary-repository-place-city-autocomplete'), {'q': 'verc'})
		self.assertEqual([r['id'] for r in response.json()['results']], ['Vercelli'])

	def test_form_of_an_item_filter(self):
		self.assertEqual(self._list(form_of_an_item_select='F'), {str(self.ms_b.uuid)})

	def test_clla_section_hides_internal_ids_but_keeps_the_dating(self):
		response = self.client.get(reverse('clla_info'), {'manuscript_uuid': str(self.ms_b.uuid)})
		entry = response.json()['data'][0]
		for key in ('uuid', 'manuscript_uuid', 'dating_uuid', 'id', 'manuscript'):
			self.assertNotIn(key, entry)
		self.assertEqual(entry['dating'], 'VII 2/2')
		self.assertEqual(entry['clla_no'], '204')


class DataConsistencyTests(TestCase):
	def setUp(self):
		ms = Manuscripts.objects.create(name='Consistency manuscript', display_as_main=True)
		self.ms = ms
		for genre in ('Sacramentaria Gallicana', 'Sacramentaria Gallicana', 'Sacramentaria gallicana',
				'Sacramentariy Gallicana', 'Sacramentaria Typi P', 'Sacramentaria Typi S'):
			Clla.objects.create(manuscript_uuid=ms, liturgical_genre=genre)
		self.user = get_user_model().objects.create_superuser(username='dc-admin', password='Secret123!pass')

	def _groups(self, **kwargs):
		from indexerapp import data_consistency as dc
		result = dc.find_groups('Clla', ['liturgical_genre'], **kwargs)
		return [sorted(v['value'] for v in g['variants']) for g in result['groups']]

	def test_case_only_by_default(self):
		self.assertEqual(self._groups(), [['Sacramentaria Gallicana', 'Sacramentaria gallicana']])

	def test_typos_within_the_allowed_distance(self):
		groups = self._groups(max_distance=1)
		self.assertIn(['Sacramentaria Gallicana', 'Sacramentaria gallicana', 'Sacramentariy Gallicana'], groups)
		self.assertIn(['Sacramentaria Typi P', 'Sacramentaria Typi S'], groups)
		self.assertEqual(self._groups(max_distance=1, min_length=30), [['Sacramentaria Gallicana', 'Sacramentaria gallicana']])

	def test_rewrite_values(self):
		from indexerapp import data_consistency as dc
		summary = dc.apply_groups('Clla', ['liturgical_genre'], 'values', [
			{'keep': 'Sacramentaria Gallicana', 'variants': ['Sacramentaria gallicana', 'Sacramentariy Gallicana']}])
		self.assertEqual(summary['rows_changed'], 2)
		self.assertEqual(Clla.objects.filter(liturgical_genre='Sacramentaria Gallicana').count(), 4)
		self.assertEqual(Clla.objects.filter(liturgical_genre='Sacramentaria Typi P').count(), 1)

	def test_merge_records_moves_foreign_keys_and_records_the_delete(self):
		from indexerapp import data_consistency as dc
		keep = ScriptNames.objects.create(name='Caroline minuscule')
		duplicate = ScriptNames.objects.create(name='caroline  minuscule')
		self.ms.main_script_uuid = duplicate
		self.ms.save()
		result = dc.find_groups('ScriptNames', ['name'], mode='records')
		self.assertEqual(len(result['groups']), 1)
		summary = dc.apply_groups('ScriptNames', ['name'], 'records', [{'keep': keep.pk, 'merge': [duplicate.pk]}])
		self.assertEqual(summary['records_deleted'], 1)
		self.ms.refresh_from_db()
		self.assertEqual(self.ms.main_script_uuid_id, keep.uuid)
		self.assertFalse(ScriptNames.objects.filter(pk=duplicate.pk).exists())
		self.assertTrue(DeletedRecord.objects.filter(object_uuid=duplicate.uuid).exists())

	def test_merge_contributors_moves_many_to_many_links(self):
		from indexerapp import data_consistency as dc
		keep = Contributors.objects.create(first_name='Anna', last_name='Nowak')
		duplicate = Contributors.objects.create(first_name='Anna', last_name='nowak')
		content = Content.objects.create(manuscript_uuid=self.ms, sequence_in_ms=1)
		content.authors.add(duplicate, keep)
		dc.apply_groups('Contributors', ['last_name'], 'records', [{'keep': keep.pk, 'merge': [duplicate.pk]}])
		self.assertEqual(list(content.authors.all()), [keep])

	def test_view_requires_login_and_superuser_to_apply(self):
		url = reverse('data_consistency')
		self.assertEqual(self.client.get(url).status_code, 401)
		editor = get_user_model().objects.create_user(username='dc-editor', password='Secret123!pass')
		from django.contrib.auth.models import Permission
		editor.user_permissions.add(Permission.objects.get(codename='change_manuscripts'))
		self.client.force_login(editor)
		self.assertEqual(self.client.get(url).status_code, 200)
		check = self.client.post(url, data=json.dumps({'action': 'check', 'model': 'Clla', 'fields': ['liturgical_genre']}),
			content_type='application/json')
		self.assertEqual(check.json()['group_count'], 1)
		apply_payload = {'action': 'apply', 'model': 'Clla', 'fields': ['liturgical_genre'], 'mode': 'values', 'confirm': True,
			'groups': [{'keep': 'Sacramentaria Gallicana', 'variants': ['Sacramentaria gallicana']}]}
		self.assertEqual(self.client.post(url, data=json.dumps(apply_payload), content_type='application/json').status_code, 403)
		self.client.force_login(self.user)
		response = self.client.post(url, data=json.dumps(apply_payload), content_type='application/json')
		self.assertEqual(response.status_code, 200, response.content)
		self.assertEqual(response.json()['summary']['rows_changed'], 1)

	@override_settings(ETL_ALLOW_MAIN_EDITS=False)
	def test_main_tables_are_not_repaired_outside_the_master(self):
		keep = ScriptNames.objects.create(name='Uncial script')
		duplicate = ScriptNames.objects.create(name='Uncial  script')
		self.client.force_login(self.user)
		response = self.client.post(reverse('data_consistency'), data=json.dumps({
			'action': 'apply', 'model': 'ScriptNames', 'fields': ['name'], 'mode': 'records', 'confirm': True,
			'groups': [{'keep': keep.pk, 'merge': [duplicate.pk]}]}), content_type='application/json')
		self.assertEqual(response.status_code, 403)
		self.assertTrue(ScriptNames.objects.filter(pk=duplicate.pk).exists())


class FixRepositoryPlacesCommandTests(TestCase):
	def test_moves_manuscripts_to_the_place_of_the_city_in_their_name(self):
		verona = Places.objects.create(city_today_local_language='Verona', repository_today_local_language='Biblioteca Capitolare')
		vercelli = Places.objects.create(city_today_local_language='Vercelli', repository_today_local_language='Biblioteca Capitolare')
		wrong = Manuscripts.objects.create(name='Vercelli, Biblioteca Capitolare, CLV', contemporary_repository_place_uuid=verona)
		right = Manuscripts.objects.create(name='Verona, Biblioteca Capitolare, XCI', contemporary_repository_place_uuid=verona)
		odd = Manuscripts.objects.create(name='Bra, Archivio, 1', contemporary_repository_place_uuid=verona)
		out = StringIO()
		call_command('fix_repository_places', stdout=out)
		wrong.refresh_from_db()
		self.assertEqual(wrong.contemporary_repository_place_uuid_id, verona.uuid)  # plan only
		call_command('fix_repository_places', '--apply', stdout=out)
		for ms in (wrong, right, odd):
			ms.refresh_from_db()
		self.assertEqual(wrong.contemporary_repository_place_uuid_id, vercelli.uuid)
		self.assertEqual(right.contemporary_repository_place_uuid_id, verona.uuid)
		self.assertEqual(odd.contemporary_repository_place_uuid_id, verona.uuid)  # repository differs: left alone
