"""Generate PUBLIC known-answer vectors from exact synthetic Python lab.
Test-only labels derive publicly known scalars in memory, never real keys.
Ed25519 private keys are fresh ephemeral and never written. No network/DB.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

SOURCE = '0567f13b57291aa5e56aeebd6a2c1afa9a932ceb'
BLOBS = {
    'courtmon/sync.py': 'bc21f94bde2985c6e668d1d065c27c6b11d7f6e5',
    'server/admincenter/keys.py': 'c84b87749a797550051c96f463ffde37595d60c3',
    'server/tests/encrypted_pop_channel_lab.py': '412d6ef2d25f4c75f861ba7df92fe5b1c16f17c4',
}
LABELS = {'client': 'courtmonitor/public-interoperability-fixture-v1/client-x25519',
          'server': 'courtmonitor/public-interoperability-fixture-v1/server-x25519'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('verified_lab',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args();root=args.verified_lab.resolve()
    for path,sha in BLOBS.items():
        raw=(root/path).read_bytes()
        if hashlib.sha1(f'blob {len(raw)}\0'.encode()+raw).hexdigest()!=sha:
            raise SystemExit('Exact public lab source mismatch')
    # No sockets/processes; no import writes into lab source.
    sys.dont_write_bytecode=True
    def guard(event,args):
        if event in {'socket.connect','socket.bind','socket.getaddrinfo','socket.getnameinfo','socket.gethostbyname','socket.gethostbyaddr','socket.sendto','subprocess.Popen'}:
            raise PermissionError('synthetic offline vector generator')
    sys.addaudithook(guard)
    sys.path[:0]=[str(root/'server/tests'),str(root/'server'),str(root)]
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from encrypted_pop_channel_lab import _transcript,_keys
    from courtmon import sync
    def digest(b):return hashlib.sha256(b).digest()
    def public(k):return k.public_key().public_bytes_raw()
    # Public labels not secret seeds: known-answer test scalars only.
    c=X25519PrivateKey.from_private_bytes(digest(LABELS['client'].encode('ascii')))
    s=X25519PrivateKey.from_private_bytes(digest(LABELS['server'].encode('ascii')))
    cs=Ed25519PrivateKey.generate();ss=Ed25519PrivateKey.generate()
    data={'owner':42,'role':1,'session':digest(b'public-test-session').hex(),
          'device':digest(b'public-test-device').hex(),'previous':None,
          'generation':digest(b'public-test-generation').hex(),'fingerprint':digest(public(cs)).hex(),
          'client_eph':public(c).hex(),'server_eph':public(s).hex(),
          'server_fingerprint':digest(public(ss)).hex(),'nonce':digest(b'public-test-handshake-nonce').hex(),
          'issued':1800000000,'expires':1800000060,'grant_expires':1800000900}
    transcript=_transcript(data);request_key,response_key=_keys(c,public(s),transcript)
    assert (request_key,response_key)==_keys(s,public(c),transcript)
    nonce=digest(b'public-test-operation-nonce').hex()
    request=[nonce,['add',0,'https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555']]
    packet=sync.seal(request_key,request)
    reply={'reply_to':digest(packet.encode('ascii')).hex(),'result':{'accepted':1}}
    confirmation={'generation':data['generation'],'transcript':digest(transcript).hex()}
    vector={'label':'PUBLIC SYNTHETIC KNOWN-ANSWER TEST ONLY','source':SOURCE,'labels':LABELS,'transcript':data,
            'transcriptHash':digest(transcript).hex(),'clientSigningPublic':public(cs).hex(),
            'serverSigningPublic':public(ss).hex(),'serverSignature':ss.sign(b'server/1\0'+transcript).hex(),
            'clientSignature':cs.sign(b'client/1\0'+transcript).hex(),
            'requestKeyHash':digest(request_key).hex(),'responseKeyHash':digest(response_key).hex(),
            'requestPlain':request,'requestPacket':packet,'responsePlain':reply,
            'responsePacket':sync.seal(response_key,reply),'confirmationPlain':confirmation,
            'confirmationPacket':sync.seal(response_key,confirmation)}
    # No raw scalar, shared secret, signing private key or AES key serialized.
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',encoding='utf-8',newline='\n') as f:json.dump(vector,f,indent=2,sort_keys=True,ensure_ascii=False);f.write('\n')
    print('Public synthetic fixture generated from exact source; no keys printed')


if __name__=='__main__':main()
