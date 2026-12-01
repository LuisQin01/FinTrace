import httpx
import pytest
from fintrace.model import ModelClient, ModelError, Plan, validate_claims


async def test_model_rejects_unstructured_response_without_logging_body():
    async def handler(request):
        return httpx.Response(200, json={'choices':[{'message':{'content':'not json secret'}}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = ModelClient('https://example.invalid/v1', 'test-key', 'test-model', http=http)
        with pytest.raises(ModelError) as exc:
            await client.plan('问题')
        assert exc.value.code == 'invalid_model_response'
        assert 'secret' not in str(exc.value)


def test_citations_must_support_the_same_assertion_not_just_exist():
    facts = [{'id':'a1','evidence_ids':['e1']}, {'id':'a2','evidence_ids':['e2']}]
    evidence = [{'id':'e1'}, {'id':'e2'}]
    assert not validate_claims([{'text':'错配','assertion_ids':['a1'],'evidence_ids':['e2']}], facts, evidence)
    assert validate_claims([{'text':'对应','assertion_ids':['a1'],'evidence_ids':['e1']}], facts, evidence)


def test_plan_cannot_introduce_arbitrary_query_or_predicate():
    with pytest.raises(ValueError):
        Plan.model_validate({'intent':'relation_paths','entities':['A','B'],'predicates':['EXECUTE'],'cypher':'DELETE'})


async def test_two_entity_neighbor_plan_is_rejected_before_ignoring_second_entity():
    async def handler(request):
        return httpx.Response(200, json={'choices': [{'message': {'content':
            '{"intent":"direct_relations","entities":["A","F"],"predicates":[],"direction":"out"}'}}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = ModelClient('https://example.invalid/v1', 'test-key', 'test-model', http=http)
        with pytest.raises(ModelError) as exc:
            await client.plan('A和F之间是否存在关系？')
        assert exc.value.code == 'invalid_model_response'


async def test_provider_timeout_has_stable_redacted_error():
    async def handler(request):
        raise httpx.ReadTimeout('sensitive provider detail')
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = ModelClient('https://example.invalid/v1', 'test-key', 'test-model', http=http)
        with pytest.raises(ModelError) as exc:
            await client.plan('问题')
        assert exc.value.code == 'model_timeout'
        assert exc.value.retryable is True
        assert 'sensitive' not in str(exc.value)
