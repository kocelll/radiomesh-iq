#include "mesh_text.hpp"
#include "packet.hpp"
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QMessageAuthenticationCode>
#include <QJsonArray>
#include <QJsonDocument>
#include <QFile>
#include <QDir>
#include <QSet>
#include <QStringDecoder>
#include <stdexcept>
#ifdef _WIN32
#include <windows.h>
#include <bcrypt.h>
#else
#include <openssl/evp.h>
#include <memory>
#endif
namespace {
// Wire format checked against MeshCore Utils.cpp, Mesh.cpp and
// helpers/BaseChatMesh.cpp. Native platform crypto; no firmware code copied.
QByteArray decryptAes(const QByteArray& key,const QByteArray& cipher){
#ifdef _WIN32
    struct Algorithm {BCRYPT_ALG_HANDLE handle=nullptr;~Algorithm(){if(handle)BCryptCloseAlgorithmProvider(handle,0);}} algorithm;
    if(BCryptOpenAlgorithmProvider(&algorithm.handle,BCRYPT_AES_ALGORITHM,nullptr,0)<0 ||
       BCryptSetProperty(algorithm.handle,BCRYPT_CHAINING_MODE,reinterpret_cast<PUCHAR>(const_cast<wchar_t*>(BCRYPT_CHAIN_MODE_ECB)),sizeof(BCRYPT_CHAIN_MODE_ECB),0)<0)
        throw std::runtime_error("AES provider unavailable");
    ULONG length=0,written=0;
    if(BCryptGetProperty(algorithm.handle,BCRYPT_OBJECT_LENGTH,reinterpret_cast<PUCHAR>(&length),sizeof(length),&written,0)<0)
        throw std::runtime_error("AES key buffer unavailable");
    QByteArray object(length,0);
    struct Key {BCRYPT_KEY_HANDLE handle=nullptr;~Key(){if(handle)BCryptDestroyKey(handle);}} handle;
    if(BCryptGenerateSymmetricKey(algorithm.handle,&handle.handle,reinterpret_cast<PUCHAR>(object.data()),length,
        reinterpret_cast<PUCHAR>(const_cast<char*>(key.constData())),16,0)<0)throw std::runtime_error("AES key initialization failed");
    QByteArray plain(cipher.size(),0);
    if(BCryptDecrypt(handle.handle,reinterpret_cast<PUCHAR>(const_cast<char*>(cipher.constData())),ULONG(cipher.size()),nullptr,
        nullptr,0,reinterpret_cast<PUCHAR>(plain.data()),ULONG(plain.size()),&written,0)<0 || written!=ULONG(plain.size()))
        throw std::runtime_error("AES decrypt failed");
    return plain;
#else
    std::unique_ptr<EVP_CIPHER_CTX,decltype(&EVP_CIPHER_CTX_free)> context(EVP_CIPHER_CTX_new(),EVP_CIPHER_CTX_free);
    QByteArray plain(cipher.size()+16,0);int length=0,tail=0;
    if(!context || EVP_DecryptInit_ex(context.get(),EVP_aes_128_ecb(),nullptr,reinterpret_cast<const unsigned char*>(key.constData()),nullptr)!=1 ||
       EVP_CIPHER_CTX_set_padding(context.get(),0)!=1 || EVP_DecryptUpdate(context.get(),reinterpret_cast<unsigned char*>(plain.data()),&length,
       reinterpret_cast<const unsigned char*>(cipher.constData()),int(cipher.size()))!=1 ||
       EVP_DecryptFinal_ex(context.get(),reinterpret_cast<unsigned char*>(plain.data())+length,&tail)!=1)
        throw std::runtime_error("AES decrypt failed");
    plain.resize(length+tail);return plain;
#endif
}
QByteArray normalizeKey(QString value){
    value=value.trimmed();if(value.startsWith("0x",Qt::CaseInsensitive))value.remove(0,2);
    auto bytes=value.toLatin1();bool hex=bytes.size()==32 || bytes.size()==64;
    for(auto c:bytes)if(!((c>='0' && c<='9') || (c>='a' && c<='f') || (c>='A' && c<='F')))hex=false;
    auto decoded=hex?QByteArray::fromHex(bytes):QByteArray::fromBase64(bytes,QByteArray::AbortOnBase64DecodingErrors);
    if(decoded.size()!=16 && decoded.size()!=32)throw std::runtime_error("Niepoprawny klucz MeshCore: wymagane 16 lub 32 bajty HEX/Base64.");
    return decoded;
}
}
QString defaultMeshKeysPath(){
    auto local=qEnvironmentVariable("LOCALAPPDATA");
    const auto path=local.isEmpty()?QDir::homePath()+"/.local/share/radiomesh-iq/private/keys.json":local+"/RadioMesh IQ/private/keys.json";
    return QFile::exists(path)?path:QCoreApplication::applicationDirPath()+"/public-channels.json";
}
QList<MeshChannel> loadMeshChannels(const QString& path){
    QList<MeshChannel> result;
    bool publicEnabled=true;QJsonArray rows;
    if(!path.isEmpty()){
        QFile file(path);if(!file.open(QIODevice::ReadOnly) || file.size()>1024*1024)throw std::runtime_error("Nie można odczytać pliku kanałów (limit 1 MB).");
        QJsonParseError error;auto doc=QJsonDocument::fromJson(file.readAll(),&error);
        if(error.error!=QJsonParseError::NoError || !doc.isObject() || !doc.object().value("keys").isArray())throw std::runtime_error("Niepoprawny plik kanałów JSON.");
        publicEnabled=doc.object().value("meshcore_default").toObject().value("enabled").toBool(true);rows=doc.object().value("keys").toArray();
    }
    if(publicEnabled)result.append({"Public",QByteArray::fromBase64("izOH6cXN6mrJ5e26oRXNcg==")});
    for(const auto& value:rows){
        if(!value.isObject())throw std::runtime_error("Niepoprawna pozycja w pliku kanałów.");
        const auto row=value.toObject();
        if(row.value("protocol").toString("meshcore")!="meshcore" || !row.value("enabled").toBool(true))continue;
        result.append({row.value("name").toString("Kanał").left(100),normalizeKey(row.value("key").toString())});
    }
    return result;
}
MeshTextDecoder::MeshTextDecoder(QList<MeshChannel> channels){
    QSet<QByteArray> seen;
    for(const auto& channel:channels){
        if(channel.key.size()!=16 && channel.key.size()!=32)throw std::invalid_argument("Invalid channel key length");
        if(seen.contains(channel.key))continue;seen.insert(channel.key);
        auto secret=channel.key;secret.resize(32,0);
        channels_.append({channel.name,secret,quint8(QCryptographicHash::hash(channel.key,QCryptographicHash::Sha256)[0])});
    }
}
QJsonObject MeshTextDecoder::enrich(QJsonObject record)const{
    if(record.value("proto").toString()!="meshcore")return record;
    const auto header=meshHeader(record.value("raw_hex").toString());
    if(!header.valid)return record;
    static const QStringList types={"REQ","RESPONSE","TXT_MSG","ACK","ADVERT","GRP_TXT","GRP_DATA","ANON_REQ","PATH","TRACE","MULTIPART","CONTROL","TYPE12","TYPE13","TYPE14","RAW_CUSTOM"};
    record["mc_type"]=types[header.payloadType];
    if(header.payloadType!=5)return record;
    for(auto field:{"text","mc_channel","mc_name","packet_timestamp","mc_text_raw","mc_mac_valid","mc_channel_ambiguous","mc_identity_verified"})record.remove(field);
    record["decrypted"]=false;record["mc_mac_valid"]=false;
    record["confidence"]=record.value("phy_crc_valid").toBool()?"CRC PHY":"niezweryfikowana";
    const auto& body=header.payload;
    if(body.size()<19 || (body.size()-3)%16 || body.size()>184)return record;
    const auto cipher=body.mid(3);QList<std::pair<QString,QByteArray>> matches;
    for(const auto& channel:channels_){
        if(channel.hash!=quint8(body[0]))continue;
        const auto mac=QMessageAuthenticationCode::hash(cipher,channel.secret,QCryptographicHash::Sha256);
        const unsigned difference=(quint8(mac[0])^quint8(body[1]))|(quint8(mac[1])^quint8(body[2]));
        if(!difference)matches.append({channel.name,channel.secret});
    }
    if(matches.size()!=1){if(matches.size()>1)record["mc_channel_ambiguous"]=true;return record;}
    const auto plain=decryptAes(matches[0].second,cipher);
    record["mc_mac_valid"]=true;
    if(plain.size()<5 || (quint8(plain[4])>>2)!=0)return record;
    auto bytes=plain.mid(5);const auto end=bytes.indexOf('\0');if(end>=0)bytes.truncate(end);
    QStringDecoder utf8(QStringDecoder::Utf8);auto message=QString(utf8(bytes));if(utf8.hasError())return record;
    quint32 time=0;for(unsigned i=0;i<4;++i)time|=quint32(quint8(plain[i]))<<(8*i);
    record["packet_timestamp"]=qint64(time);record["mc_text_raw"]=message;record["text"]=message;
    const auto separator=message.indexOf(": ");
    // Companion node names occupy at most 31 UTF-8 bytes plus a terminator.
    if(separator>0 && message.left(separator).toUtf8().size()<=31){
        const auto name=message.left(separator);
        record["mc_name"]=name;
        record["from"]="MC:"+name.toUpper();
        record["text"]=message.mid(separator+2);
    }
    record["mc_identity_verified"]=false;record["mc_channel"]=matches[0].first;
    record["decrypted"]=true;record["confidence"]="MAC kanału OK";record["summary"]=record["text"];
    return record;
}
