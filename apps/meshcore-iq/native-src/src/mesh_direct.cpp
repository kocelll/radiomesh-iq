#include "mesh_direct.hpp"
#include "packet.hpp"
#include "crypto.hpp"
#include "storage.hpp"
#include "monocypher.h"
#include "monocypher-ed25519.h"
#include <QFile>
#include <QJsonDocument>
#include <QJsonArray>
#include <QMessageAuthenticationCode>
#include <QStringDecoder>
#include <QtEndian>
#include <stdexcept>
namespace {
QByteArray key(QString text,int size){auto hex=text.toLatin1();if(hex.size()!=size*2)throw std::runtime_error("MeshCore DM: niepoprawny rozmiar klucza HEX");for(auto c:hex)if(!QByteArray("0123456789abcdefABCDEF").contains(c))throw std::runtime_error("MeshCore DM: niepoprawny klucz HEX");return QByteArray::fromHex(hex);}
auto ptr(QByteArray& a){return reinterpret_cast<uint8_t*>(a.data());}
auto ptr(const QByteArray& a){return reinterpret_cast<const uint8_t*>(a.constData());}
void validate(const MeshIdentity& identity){if(identity.secret.size()!=64 || identity.publicKey.size()!=32)throw std::runtime_error("MeshCore DM: wymagany klucz prywatny expanded 64 B i publiczny 32 B");QByteArray derived(32,0);crypto_eddsa_scalarbase(ptr(derived),ptr(identity.secret));if(derived!=identity.publicKey)throw std::runtime_error("MeshCore DM: klucz prywatny nie pasuje do publicznego");}
}
MeshDirectDecoder::MeshDirectDecoder(QList<MeshIdentity> identities,QList<MeshPeer> peers):identities_(std::move(identities)),peers_(std::move(peers)){for(const auto& i:identities_)validate(i);for(const auto& p:peers_)if(p.publicKey.size()!=32)throw std::runtime_error("MeshCore DM: publiczny klucz kontaktu musi mieć 32 B");}
MeshDirectDecoder::MeshDirectDecoder(const QString& path){
    QJsonObject root;if(!path.isEmpty()){QFile file(path);if(!file.open(QIODevice::ReadOnly) || file.size()>1024*1024)throw std::runtime_error("Nie można odczytać konfiguracji MeshCore DM");QJsonParseError error;auto document=QJsonDocument::fromJson(file.readAll(),&error);if(error.error!=QJsonParseError::NoError || !document.isObject())throw std::runtime_error("Niepoprawna konfiguracja MeshCore DM");root=document.object();}
    for(auto v:root.value("meshcore_identities").toArray()){auto row=v.toObject();if(!row.value("enabled").toBool(true))continue;if(identities_.size()>=16)throw std::runtime_error("MeshCore DM: limit 16 tożsamości");MeshIdentity i;i.name=row.value("name").toString("Własny węzeł");i.publicKey=key(row.value("public_key").toString(),32);
        if(row.contains("seed")){auto seed=key(row.value("seed").toString(),32);i.secret=QByteArray(64,0);crypto_sha512(ptr(i.secret),ptr(seed),seed.size());i.secret[0]=char(quint8(i.secret[0])&248);i.secret[31]=char((quint8(i.secret[31])&63)|64);crypto_wipe(seed.data(),seed.size());}
        else i.secret=key(row.value("private_key").toString(),64);validate(i);identities_.append(i);
    }
    for(auto v:root.value("meshcore_peers").toArray()){auto row=v.toObject();if(!row.value("enabled").toBool(true))continue;peers_.append({row.value("name").toString(),key(row.value("public_key").toString(),32)});if(peers_.size()>10000)throw std::runtime_error("MeshCore DM: limit kontaktów");}
    auto nodes=NodeStore(nativeDataPath()+"/nodes.json").read();for(auto it=nodes.begin();it!=nodes.end();++it)if(it.key().size()==64){auto node=it.value().toObject();if(node.value("signature_verified").toBool()){node["mc_signature_valid"]=true;node["mc_identity_verified"]=true;node["mc_pubkey"]=it.key();observeAdvert(node);}}
}
void MeshDirectDecoder::observeAdvert(const QJsonObject& r){if(!r.value("mc_signature_valid").toBool() || !r.value("mc_identity_verified").toBool())return;auto value=r.value("mc_pubkey").toString();QByteArray pub;try{pub=key(value,32);}catch(...){return;}for(auto& p:peers_)if(p.publicKey==pub){if(!r.value("mc_name").toString().isEmpty())p.name=r.value("mc_name").toString();return;}if(peers_.size()<10000)peers_.append({r.value("mc_name").toString(),pub});}
QJsonObject MeshDirectDecoder::enrich(QJsonObject r){
    if(r.value("proto")!="meshcore")return r;auto header=meshHeader(r.value("raw_hex").toString());if(!header.valid)return r;
    if(header.payloadType==3 && header.payload.size()==4){r["ack_hash"]=QString::fromLatin1(header.payload.toHex());r["summary"]="ACK · "+r.value("ack_hash").toString();return r;}
    if(header.payloadType!=0 && header.payloadType!=1 && header.payloadType!=2 && header.payloadType!=7 && header.payloadType!=8)return r;
    for(auto name:{"text","mc_name","mc_channel","decrypted","mc_mac_valid","mc_identity_verified","plaintext_hex"})r.remove(name);
    r["decrypted"]=false;const auto& body=header.payload;int prefix=header.payloadType==7?33:2;if(body.size()<prefix+18 || (body.size()-prefix-2)%16 || body.size()>184)return r;
    auto cipher=body.mid(prefix+2);QList<QJsonObject> matches;
    for(const auto& identity:identities_){
        QList<MeshPeer> candidates=peers_;if(header.payloadType==7)candidates={{"",body.mid(1,32)}};
        for(const auto& peer:candidates){bool incoming=quint8(body[0])==quint8(identity.publicKey[0]) && (header.payloadType==7 || quint8(body[1])==quint8(peer.publicKey[0]));bool outgoing=header.payloadType!=7 && quint8(body[1])==quint8(identity.publicKey[0]) && quint8(body[0])==quint8(peer.publicKey[0]);if(!incoming && !outgoing)continue;
            auto cacheKey=identity.publicKey+peer.publicKey;auto secret=shared_.value(cacheKey);if(secret.isEmpty()){QByteArray mont(32,0);secret=QByteArray(32,0);crypto_eddsa_to_x25519(ptr(mont),ptr(peer.publicKey));crypto_x25519(ptr(secret),ptr(identity.secret),ptr(mont));if(secret==QByteArray(32,0))continue;if(shared_.size()>=256)shared_.clear();shared_[cacheKey]=secret;}
            auto mac=QMessageAuthenticationCode::hash(cipher,secret,QCryptographicHash::Sha256);unsigned difference=(quint8(mac[0])^quint8(body[prefix]))|(quint8(mac[1])^quint8(body[prefix+1]));if(difference)continue;
            auto plain=aesEcb(secret.left(16),cipher,false);QJsonObject decoded{{"decrypted",true},{"mc_mac_valid",true},{"mc_identity_verified",false},{"confidence","MAC DM OK · bez podpisu wiadomości"},{"mc_channel","Prywatna"},{"from",QString::fromLatin1((incoming?peer.publicKey:identity.publicKey).toHex())},{"to",QString::fromLatin1((incoming?identity.publicKey:peer.publicKey).toHex())},{"plaintext_hex",QString::fromLatin1(plain.toHex())}};
            decoded["mc_name"]=incoming?(peer.name.isEmpty()?QString::fromLatin1(peer.publicKey.toHex().left(12)):peer.name):identity.name;
            if(incoming && outgoing && identity.publicKey!=peer.publicKey){decoded["mc_dm_direction_ambiguous"]=true;decoded["from"]="niejednoznaczny kierunek DM";decoded["to"]="niejednoznaczny kierunek DM";decoded["mc_name"]="DM · kierunek niejednoznaczny";}
            if(header.payloadType==2){if(plain.size()<5)continue;decoded["packet_timestamp"]=qint64(qFromLittleEndian<quint32>(plain.constData()));decoded["text_type"]=quint8(plain[4])>>2;auto bytes=plain.mid(5);int zero=bytes.indexOf('\0');if(zero>=0)bytes.truncate(zero);QStringDecoder utf8(QStringDecoder::Utf8);QString text=utf8(bytes);if(utf8.hasError())continue;if((quint8(plain[4])>>2)==0 || (quint8(plain[4])>>2)==1){decoded["text"]=text;decoded["summary"]=text;}else decoded["summary"]="DM · niestandardowy tekst, dane w RAW";}
            else decoded["summary"]=QString("Dane prywatne · typ %1 · MAC OK").arg(header.payloadType);
            bool duplicate=false;for(const auto& match:matches)if(match.value("from")==decoded.value("from") && match.value("to")==decoded.value("to"))duplicate=true;if(!duplicate)matches.append(decoded);
        }
    }
    if(matches.size()!=1){if(matches.size()>1)r["mc_dm_ambiguous"]=true;return r;}for(auto it=matches[0].begin();it!=matches[0].end();++it)r[it.key()]=it.value();return r;
}
