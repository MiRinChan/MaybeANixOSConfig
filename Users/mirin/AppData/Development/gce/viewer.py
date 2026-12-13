"""Issue short-lived read-only tokens on the controller. Never send the gcloud identity."""
import json
from drive import API, Window, check, command, http


def principal(project):
    return f'cef-cache-reader@{project}.iam.gserviceaccount.com'


def read_token(project):
    sa = principal(project)
    endpoint = 'https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/' + sa + ':generateAccessToken'
    body = json.dumps({'scope':['https://www.googleapis.com/auth/drive.readonly'], 'lifetime':'900s'}).encode()
    access = command('gcloud','auth','print-access-token')
    _, _, data = http(endpoint,'POST',body,{'Authorization':'Bearer '+access,
                                             'Content-Type':'application/json'})
    return json.loads(data)['accessToken']


def grant(drive, project):
    folder = drive.folders['objects']
    url = API + '/drive/v3/files/' + folder + '/permissions'
    headers = {'Authorization':'Bearer '+drive.access(), 'Content-Type':'application/json'}
    sa = principal(project)
    _, _, body = http(url + '?fields=permissions(emailAddress,role)', headers=headers)
    for perm in json.loads(body)['permissions']:
        if perm.get('emailAddress') == sa:
            check(perm['role'] == 'reader', 'Unexpected Drive permission')
            return
    _, _, result = http(url + '?sendNotificationEmail=false', 'POST',
                        json.dumps(dict(type='user',role='reader',emailAddress=sa)).encode(),headers)
    check(json.loads(result)['role']=='reader','Drive permission failed')
