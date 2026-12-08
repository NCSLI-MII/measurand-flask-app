#! /usr/bin/env python3
# vim:fenc=utf-8
#
# Copyright © 2024 Ryan Mackenzie White <ryan.white4@canada.ca>
#
# Distributed under terms of the Copyright © Her Majesty the Queen in Right of Canada, as represented by the Minister of Statistics Canada, 2019. license.

"""
Load BIPM KCDB reference data and CMCs.

Local mode (use_api=False, use_cmc_api=False) reads the committed files in
``parms['kcdb']`` and is what ``dbinit.py --kcdb`` runs. CMCs are linked to
measurand taxa by name, so the taxonomy must be loaded first; names that match
no taxon are counted in ``unmatched_measurands``. The API modes fetch from the
BIPM KCDB API (and can rewrite the local files with update_resources).
"""
import json
import logging
from collections import Counter

import requests
from sqlalchemy import select

from miiflask.flask.models import schemas
from miiflask.flask.models import kcdb as model
from miiflask.flask.models.taxonomy import MeasurandTaxon

LOG = logging.getLogger("kcdb_mapper")


class KcdbMapper:
    def __init__(self, session, parms):
        self._use_api = parms["use_api"]
        self._updateResources = parms['update_resources']
        self._use_cmc_api = parms['use_cmc_api']
        self._kcdb_path = parms['kcdb']
        self._kcdb_cmc_data = parms['kcdb_cmc_data']
        self._kcdb_cmc_api_countries = parms['kcdb_cmc_api_countries']
        self.api_ref = 'https://www.bipm.org/api/kcdb/referenceData'
        self.headers = {'accept': 'application/json',
                        'Content-Type': 'application/json'
                        }
        self._service_classifications = []
        self._quantities = []
        self._schemas = {
            "serviceclass": schemas.KcdbServiceClassSchema(),
            "quantity": schemas.KcdbQuantitySchema(),
            "area": schemas.KcdbAreaSchema(),
            "branch": schemas.KcdbBranchSchema(),
            "service": schemas.KcdbServiceSchema(),
            "subservice": schemas.KcdbSubserviceSchema(),
            "individualservice": schemas.KcdbIndividualServiceSchema(),
            "instrument": schemas.KcdbInstrumentSchema(),
            "instrumentmethod": schemas.KcdbInstrumentMethodSchema(),
            'cmc': schemas.KcdbCmcSchema()
        }
        self.Session = session
        # CMC -> taxon linking (local mode)
        self._taxa_by_name = None
        self.linked_measurands = Counter()
        self.unmatched_measurands = Counter()

    def _getRefDataQuantities(self):
        LOG.info("Get reference data quantities from the KCDB API")
        output = requests.get(f'{self.api_ref}/quantity', headers=self.headers)
        result = json.loads(output.content)
        for q in result["referenceData"]:
            self._transformKcdbObject(q,
                                      model.KcdbQuantity,
                                      self._schemas['quantity'])

    def _getKcdbRefData(self):

        self._getRefDataQuantities()

        LOG.info("Get reference data from the KCDB API")
        output = requests.get(f'{self.api_ref}/metrologyArea',
                              headers=self.headers,
                              params={'domainCode': 'PHYSICS'})

        result = json.loads(output.content)
        reference_data = {}
        self._service_classifications.append(['Id',
                                              'Area Id',
                                              'Area',
                                              'Branch Id',
                                              'Branch',
                                              'Service',
                                              'Subservice',
                                              'IndividualService']
                                             )
        reference_data['physics_areas'] = {}
        reference_data['service_classification'] = {}
        for area in result["referenceData"]:
            id_ = area['id']
            reference_data['physics_areas'][area["label"]] = area['value']
            output_branch = requests.get(f'{self.api_ref}/branch?areaId={id_}',
                                         headers=self.headers
                                         )
            result_branch = json.loads(output_branch.content)
            LOG.info("KCDB area %s", area.get('label'))
            self._transformKcdbObject(area,
                                      model.KcdbArea,
                                      self._schemas['area'])
            for branch in result_branch['referenceData']:
                id_b = branch['id']
                output_service = requests.get(f'{self.api_ref}/service?branchId={id_b}',
                                              headers=self.headers
                                              )
                result_service = json.loads(output_service.content)
                self._transformKcdbObject(branch,
                                          model.KcdbBranch,
                                          self._schemas['branch'])
                for service in result_service['referenceData']:
                    id_s = service['id']
                    output_subservice = requests.get(f'{self.api_ref}/subService?serviceId={id_s}', headers=self.headers)
                    result_subservice = json.loads(output_subservice.content)
                    self._transformKcdbObject(service,
                                              model.KcdbService,
                                              self._schemas['service']
                                              )
                    for subservice in result_subservice['referenceData']:
                        id_c = subservice['id']
                        output_idvservice = requests.get(f'{self.api_ref}/individualService?subServiceId={id_c}', headers=self.headers)
                        self._transformKcdbObject(subservice,
                                                  model.KcdbSubservice,
                                                  self._schemas['subservice']
                                                  )
                        try:
                            result_idvservice = json.loads(output_idvservice.content)
                        except Exception:
                            LOG.warning("Invalid subservice id: %s / %s %s / %s %s / %s %s",
                                        area['value'], branch['label'], branch['value'],
                                        service['label'], service['value'],
                                        subservice['label'], subservice['value'])
                            continue
                        for idvservice in result_idvservice['referenceData']:
                            id_v = ".".join([area['label'],
                                             branch['label'],
                                             service['label'],
                                             subservice['label'],
                                             idvservice['label']])
                            reference_data['service_classification'][id_v] = [
                                           area['value'],
                                           branch['label'],
                                           branch['value'],
                                           service['value'],
                                           subservice['value'],
                                           idvservice['value']]
                            serviceClass = [id_v,
                                            area['label'],
                                            area['value'],
                                            branch['label'],
                                            branch['value'],
                                            service['value'],
                                            subservice['value'],
                                            idvservice['value']
                                            ]
                            self._transformKcdbObject(idvservice,
                                                      model.KcdbIndividualService,
                                                      self._schemas['individualservice']
                                                      )
                            self._transformKcdbServiceClass(serviceClass)

    def _ref(self, type_, ref):
        """Reference-data object for {'id': ...} (or None), via the identity map."""
        return self.Session.get(type_, ref['id']) if ref else None

    def _taxon(self, name):
        if self._taxa_by_name is None:
            self._taxa_by_name = {t.name: t for t in self.Session.scalars(select(MeasurandTaxon))}
        return self._taxa_by_name.get(name)

    def _getCmcMetadataLocal(self, cmc, obj):
        # Linking measurands is only possible with local metadata (by taxon name).
        for m in obj['measurands'] or []:
            measurand = self._taxon(m['name'])
            if measurand is None:
                self.unmatched_measurands[m['name']] += 1
            else:
                self.linked_measurands[m['name']] += 1
                cmc.measurands.append(measurand)

        for attr, type_ in (('area', model.KcdbArea),
                            ('branch', model.KcdbBranch),
                            ('service', model.KcdbService),
                            ('subservice', model.KcdbSubservice),
                            ('individualservice', model.KcdbIndividualService),
                            ('quantity', model.KcdbQuantity)):
            ref = self._ref(type_, obj[attr])
            if ref is not None:
                setattr(cmc, attr, ref)

        # Instruments and methods not in the reference data are created from the value.
        for attr, type_ in (('instrument', model.KcdbInstrument),
                            ('instrumentmethod', model.KcdbInstrumentMethod)):
            if not obj[attr]:
                continue
            ref = self._ref(type_, obj[attr]) if isinstance(obj[attr], dict) else None
            if ref is None:
                ref = type_()
                ref.value = obj[attr]
                self.Session.add(ref)
            setattr(cmc, attr, ref)

        for parm in obj['parameters']:
            parameter = model.KcdbParameter()
            parameter.name = parm['name']
            parameter.value = parm['value']
            self.Session.add(parameter)
            cmc.parameters.append(parameter)

    def _getCmcMetadata(self, cmc, obj):
        LOG.debug('Linking CMC %s, %s with metadata', cmc.id, cmc.kcdbCode)
        area = (self.Session.query(model.KcdbArea)
                .filter(model.KcdbArea.label == obj['metrologyAreaLabel'])
                .first()
                )
        branch = (self.Session.query(model.KcdbBranch)
                  .filter(model.KcdbBranch.value == obj['branchValue'])
                  .first()
                  )
        service = (self.Session.query(model.KcdbService)
                   .filter(model.KcdbService.value == obj['serviceValue'])
                   .first()
                   )
        subservice = (self.Session.query(model.KcdbSubservice)
                      .filter(model.KcdbSubservice.value == obj['subServiceValue'])
                      .first()
                      )
        individualservice = (self.Session.query(model.KcdbIndividualService)
                             .filter(model.KcdbIndividualService.value == obj['individualServiceValue'])
                             .first()
                             )
        quantity = (self.Session.query(model.KcdbQuantity)
                    .filter(model.KcdbQuantity.value == obj['quantityValue'])
                    .first()
                    )
        if obj['instrument']:
            instrument = (self.Session.query(model.KcdbInstrument)
                          .filter(model.KcdbInstrument.value == obj['instrument'])
                          .first()
                          )
        else:
            instrument = None
        if obj['instrumentMethod']:
            instrumentMethod = (self.Session.query(model.KcdbInstrumentMethod)
                                .filter(model.KcdbInstrumentMethod.value == obj['instrumentMethod'])
                                .first()
                                )
        else:
            instrumentMethod = None
        
        if area:
            cmc.area = area
        if branch:
            cmc.branch = branch
        if service:
            cmc.service = service
        if subservice:
            cmc.subservice = subservice
        if individualservice:
            cmc.individualservice = individualservice
        if quantity:
            cmc.quantity = quantity
        if instrument:
            cmc.instrument = instrument
        else:
            if obj['instrument']:
                instrument = model.KcdbInstrument()
                instrument.value = obj['instrument']
                self.Session.add(instrument)
                cmc.instrument = instrument
        if instrumentMethod:
            cmc.instrumentmethod = instrumentMethod
        else:
            if obj['instrumentMethod']:
                instrumentMethod = model.KcdbInstrumentMethod()
                instrumentMethod.value = obj['instrumentMethod']
                self.Session.add(instrumentMethod)
                cmc.instrumentmethod = instrumentMethod
        for parm in obj['parameters']:
            parameter = model.KcdbParameter()
            parameter.name = parm['parameterName']
            parameter.value = parm['parameterValue']
            self.Session.add(parameter)
            cmc.parameters.append(parameter)


    def _getPhysicsCmcDataLocal(self):
        with open(f'{self._kcdb_path}/{self._kcdb_cmc_data}') as f:
            objs = json.load(f)
        with self.Session.no_autoflush:
            for obj in objs:
                if self.Session.get(model.KcdbCmc, obj['id']) is not None:
                    continue
                payload = {
                    'id': obj['id'],
                    'kcdbCode': obj['kcdbCode'],
                    'baseUnit': obj['baseUnit'],
                    'uncertaintyBaseUnit': obj['uncertaintyBaseUnit'],
                    'internationalStandard': obj.get('internationalStandard', None),
                    'comments': obj.get('comments', None),
                }
                cmc = self._schemas["cmc"].load(payload, session=self.Session)
                self.Session.add(cmc)
                try:
                    self._getCmcMetadataLocal(cmc, obj)
                except Exception:
                    LOG.error("Failed to load CMC %s (%s)", obj.get('id'), obj.get('kcdbCode'))
                    raise
        LOG.info("Loaded %s CMCs from %s; taxon links %s, unmatched taxon names %s",
                 len(objs), self._kcdb_cmc_data, sum(self.linked_measurands.values()),
                 dict(self.unmatched_measurands) or "none")

    def _getPhysicsCmcData(self):
        api_ref = 'https://www.bipm.org/api/kcdb/cmc/searchData/physics'
        headers = {'accept': 'application/json',
                   'Content-Type': 'application/json'
                   }
        data = {
          "page": 0,
          "pageSize": 20,
          "metrologyAreaLabel": None,
          "showTable": False,
          "countries": self._kcdb_cmc_api_countries,
        }

        for area in self.Session.query(model.KcdbArea).all():
            data['metrologyAreaLabel'] = area.label
            LOG.info("Request CMCs for %s", area)
            data['page'] = 0
            while True:
                output = requests.post(f'{api_ref}',
                                       headers=headers,
                                       data=json.dumps(data)
                                       )
                result = json.loads(output.content)
                if len(result['data']) == 0:
                    break
                data['page'] = data['page']+1
                for obj in result['data']:
                    cmc = (
                            self.Session.query(model.KcdbCmc)
                            .filter(model.KcdbCmc.id == int(obj['id']))
                            .first()
                            )

                    if not cmc:
                        try:
                            payload = {
                                'id': obj['id'],
                                'kcdbCode': obj['kcdbCode'],
                                'baseUnit': obj['cmcBaseUnit']['unit'],
                                'uncertaintyBaseUnit': obj['cmcUncertaintyBaseUnit']['unit'],
                                'internationalStandard': obj['internationalStandard'],
                                'comments': obj['comments']
                            }
                            cmc = self._schemas['cmc'].load(
                                payload, session=self.Session
                            )
                            self.Session.add(cmc)
                            self._getCmcMetadata(cmc, obj)
                        except Exception:
                            LOG.error("Failed to load CMC %s", obj.get('id'))
                            raise

    def _dumpKcdbRefData(self, out_, type_, schema_):
        with open(f'{self._kcdb_path}/kcdb_{out_}.json', 'w') as fs:
            objs = self.Session.query(type_).all()
            result = schema_.dump(objs, many=True)
            # print(result)
            json.dump(result, fs, ensure_ascii=False, indent=4)

    def _dumpKcdbCmcData(self, out_, type_, schema_):
        with open(f'{self._kcdb_path}/kcdb_{out_}.json', 'w') as fs:
            objs = self.Session.query(type_).all()
            result = schema_.dump(objs, many=True)
            # print(result)
            json.dump(result, fs, ensure_ascii=False, indent=4)

    def dumpKcdbRefData(self):
        self._dumpKcdbRefData('area',
                              model.KcdbArea,
                              self._schemas["area"]
                              )
        self._dumpKcdbRefData('branch',
                              model.KcdbBranch,
                              self._schemas["branch"]
                              )
        self._dumpKcdbRefData('service',
                              model.KcdbService,
                              self._schemas["service"]
                              )
        self._dumpKcdbRefData('subservice',
                              model.KcdbSubservice,
                              self._schemas["subservice"]
                              )
        self._dumpKcdbRefData('individualservice',
                              model.KcdbIndividualService,
                              self._schemas["individualservice"]
                              )
        self._dumpKcdbRefData('quantity',
                              model.KcdbQuantity,
                              self._schemas["quantity"]
                              )
        self._dumpKcdbCmcData('cmc',
                              model.KcdbCmc,
                              self._schemas["cmc"]
                              )
        self._dumpKcdbRefData('serviceclass',
                              model.KcdbServiceClass,
                              self._schemas["serviceclass"])
        self._dumpKcdbRefData('instrument',
                              model.KcdbInstrument,
                              self._schemas["instrument"])
        self._dumpKcdbRefData('instrumentmethod',
                              model.KcdbInstrumentMethod,
                              self._schemas["instrumentmethod"])

    def _getKcdbRefDataLocal(self):
        self._transformKcdbRefDataLocal('quantity',
                                        model.KcdbQuantity,
                                        self._schemas["quantity"] 
                                        )
        self._transformKcdbRefDataLocal('area',
                                        model.KcdbArea,
                                        self._schemas["area"] 
                                        )
        self._transformKcdbRefDataLocal('branch',
                                        model.KcdbBranch,
                                        self._schemas["branch"]
                                        )
        self._transformKcdbRefDataLocal('service',
                                        model.KcdbService,
                                        self._schemas["service"]
                                        )
        self._transformKcdbRefDataLocal('subservice',
                                        model.KcdbSubservice,
                                        self._schemas["subservice"]
                                        )
        self._transformKcdbRefDataLocal('individualservice',
                                        model.KcdbIndividualService,
                                        self._schemas["individualservice"]
                                        )
        self._transformKcdbRefDataLocal('instrument',
                                        model.KcdbInstrument,
                                        self._schemas["instrument"]
                                        )
        self._transformKcdbRefDataLocal('instrumentmethod',
                                        model.KcdbInstrumentMethod,
                                        self._schemas["instrumentmethod"]
                                        )
        self._transformKcdbServiceClassLocal()

    def _transformKcdbRefDataLocal(self, out_, type_, schema_):
        with open(f'{self._kcdb_path}/kcdb_{out_}.json') as f:
            objs = json.load(f)
            for obj in objs:
                self._transformKcdbObject(obj, type_, schema_)

    def _transformKcdbObject(self, data_, type_, schema_):
        obj = (
                self.Session.query(type_)
                .filter(type_.id == data_['id'])
                .first()
                )
        if not obj:
            payload = {
                'id': data_['id'],
                'value': data_['value'],
                'label': data_['label']
            }
            obj = schema_.load(
                payload, session=self.Session
            )
            self.Session.add(obj)

    def _transformKcdbServiceClassLocal(self):
        with open(f'{self._kcdb_path}/kcdb_serviceclass.json') as f:
            objs = json.load(f)
            for obj in objs:
                service = (
                           self.Session.query(model.KcdbServiceClass)
                           .filter(model.KcdbServiceClass.id == obj['id'])
                           .first()
                           )
                if not service:
                    payload = {
                        "id": obj['id'],
                        "area_id": obj['area_id'],
                        "area": obj['area'],
                        "branch_id": obj['branch_id'],
                        "branch": obj['branch'],
                        "service": obj['service'],
                        "subservice": obj['subservice'],
                        "individualservice": obj['individualservice']
                    }
                    service = self._schemas["serviceclass"].load(
                        payload, session=self.Session
                    )
                    self.Session.add(service)

    def _transformKcdbServiceClass(self, _data):
        service = (
                   self.Session.query(model.KcdbServiceClass)
                   .filter(model.KcdbServiceClass.id == _data[0])
                   .first()
                   )
        if not service:
            payload = {
                "id": _data[0],
                "area_id": _data[1],
                "area": _data[2],
                "branch_id": _data[3],
                "branch": _data[4],
                "service": _data[5],
                "subservice": _data[6],
                "individualservice": _data[7]
            }
            service = self._schemas["serviceclass"].load(
                payload, session=self.Session
            )
            self.Session.add(service)

    def loadQuantities(self):
        if self._use_api is False:
            self._transformKcdbRefDataLocal('quantity', model.KcdbQuantity, self._schemas["quantity"])
        else:
            self._getRefDataQuantities()
    
    def loadServices(self):
        if self._use_api is False:
            self._getKcdbRefDataLocal()
            if self._use_cmc_api is True:
                self._getPhysicsCmcData()
                if self._updateResources is True:
                    self.dumpKcdbRefData()
            else:
                self._getPhysicsCmcDataLocal()
        elif self._use_api is True:
            self._getKcdbRefData()
            self._getPhysicsCmcData()
            if self._updateResources is True:
                self.dumpKcdbRefData()
