#pragma once
#include <QJsonObject>
#include <QByteArray>
#include <QList>
#include <QHash>
struct MeshIdentity{QString name;QByteArray secret,publicKey;};
struct MeshPeer{QString name;QByteArray publicKey;};
class MeshDirectDecoder{
public:
    explicit MeshDirectDecoder(const QString& configPath={});
    MeshDirectDecoder(QList<MeshIdentity> identities,QList<MeshPeer> peers);
    QJsonObject enrich(QJsonObject packet);
    void observeAdvert(const QJsonObject& packet);
private:
    QList<MeshIdentity> identities_;QList<MeshPeer> peers_;QHash<QByteArray,QByteArray> shared_;
};
